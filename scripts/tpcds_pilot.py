"""把 TPC-DS 多渠道零售雪花模型灌入演示 StarRocks，并导出 VQR 批量导入 CSV。

数据与查询来自 DuckDB 的 TPC-DS 扩展，在本机现场生成，不放入仓库。
试点结果不属于 TPC-DS 基准成绩。按 ADR 0010，本脚本只用于演示与评测，不进入 src。

在仓库根目录运行
  uv run scripts/tpcds_pilot.py load [--sf 0.1] [--force]
  uv run scripts/tpcds_pilot.py export-vqr --out <路径>
  uv run scripts/tpcds_pilot.py check

load 灌入 tpcds 的 24 张原始表，在 tpcds_dw 创建明细、汇总与应用视图。
默认生成规模为 0.1。规模变更或指定 --force 时会重建两个试点库。
check 以库内的规模标记重新生成数据，用 avelis_reader 核对表行数并逐一查询视图。

tpcds_dw 视图
  dwd_sales                       统一店铺、目录、网站的销售明细
  dwd_returns                     统一三个渠道的退货明细
  dws_channel_daily               按日与渠道统计订单、件数和金额
  dws_category_monthly            按月与商品品类、子类汇总销售额和利润
  dws_returns_category_monthly    按月与商品品类汇总退货额和件数
  ads_category_return_rate        按月与品类比较销售额和退货额
  dws_customer_yearly             按年统计各客户的跨渠道购买情况与所在州
  dws_store_weekly                 按周统计各门店的销售额和利润
  dws_inventory_weekly             按周、仓库和品类统计平均在库数量
  ads_promo_effect                 按渠道和品类比较促销与非促销销售
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path

import duckdb
import sqlglot
from pymysql import MySQLError
from sqlglot import exp
from sqlglot.errors import ErrorLevel, SqlglotError
from sqlglot.optimizer.scope import traverse_scope

import demo

VERSION = "tpcds-1"
DEFAULT_SF = 0.1
BATCH_SIZE = 4000
STATE_FILE = demo.STATE / "tpcds-pilot.json"
MARKER_TABLE = "date_dim"

TABLE_COMMENTS = {
    "call_center": "目录呼叫中心维度",
    "catalog_page": "商品目录页面维度",
    "catalog_returns": "目录渠道退货明细",
    "catalog_sales": "目录渠道销售明细",
    "customer": "客户维度",
    "customer_address": "客户地址维度",
    "customer_demographics": "客户人口属性维度",
    "date_dim": "日期维度",
    "household_demographics": "家庭人口属性维度",
    "income_band": "收入区间维度",
    "inventory": "仓库商品库存快照",
    "item": "商品维度",
    "promotion": "促销活动维度",
    "reason": "退货原因维度",
    "ship_mode": "配送方式维度",
    "store": "门店维度",
    "store_returns": "店铺渠道退货明细",
    "store_sales": "店铺渠道销售明细",
    "time_dim": "日内时间维度",
    "warehouse": "仓库维度",
    "web_page": "网站页面维度",
    "web_returns": "网站渠道退货明细",
    "web_sales": "网站渠道销售明细",
    "web_site": "网站维度",
}

# 按事实表的字段后缀复用注释。含税与含运费的金额各自保留原口径。
SALES_COLUMN_COMMENTS = {
    "sold_date_sk": "销售日期键",
    "ship_date_sk": "发货日期键",
    "item_sk": "商品键",
    "customer_sk": "客户键",
    "bill_customer_sk": "账单客户键",
    "ship_customer_sk": "收货客户键",
    "promo_sk": "促销活动键",
    "ticket_number": "店铺小票号",
    "order_number": "订单号",
    "quantity": "销售件数",
    "wholesale_cost": "单位批发成本",
    "list_price": "标价",
    "sales_price": "成交单价",
    "ext_discount_amt": "明细折扣额",
    "ext_sales_price": "明细销售额",
    "ext_wholesale_cost": "明细批发成本",
    "ext_list_price": "明细标价金额",
    "ext_tax": "明细税额",
    "ext_ship_cost": "明细配送成本",
    "coupon_amt": "优惠券抵扣额",
    "net_paid": "实付金额",
    "net_paid_inc_tax": "含税实付金额",
    "net_paid_inc_ship": "含运费实付金额",
    "net_paid_inc_ship_tax": "含运费和税的实付金额",
    "net_profit": "净利润",
}
RETURNS_COLUMN_COMMENTS = {
    "returned_date_sk": "退货日期键",
    "item_sk": "商品键",
    "customer_sk": "退货客户键",
    "returning_customer_sk": "退货客户键",
    "refunded_customer_sk": "退款客户键",
    "ticket_number": "原销售小票号",
    "order_number": "原销售订单号",
    "return_quantity": "退货件数",
    "return_amt": "退货金额",
    "return_amount": "退货金额",
    "return_tax": "退货税额",
    "return_amt_inc_tax": "含税退货金额",
    "refunded_cash": "现金退款金额",
    "reversed_charge": "原支付撤销金额",
    "net_loss": "退货净损失",
}
FACT_COLUMN_COMMENTS = {
    "store_sales": SALES_COLUMN_COMMENTS,
    "catalog_sales": SALES_COLUMN_COMMENTS,
    "web_sales": SALES_COLUMN_COMMENTS,
    "store_returns": RETURNS_COLUMN_COMMENTS,
    "catalog_returns": RETURNS_COLUMN_COMMENTS,
    "web_returns": RETURNS_COLUMN_COMMENTS,
    "inventory": {
        "date_sk": "库存快照日期键",
        "item_sk": "商品键",
        "warehouse_sk": "仓库键",
        "quantity_on_hand": "在库件数",
    },
}

TYPE_MAP = {
    "TINYINT": "TINYINT",
    "SMALLINT": "SMALLINT",
    "INTEGER": "INT",
    "BIGINT": "BIGINT",
    "HUGEINT": "LARGEINT",
    "DECIMAL": "DECIMAL({precision},{scale})",
    "VARCHAR": "VARCHAR({length})",
    "CHAR": "VARCHAR({length})",
    "DATE": "DATE",
    "TIME": "VARCHAR(16)",
    "TIMESTAMP": "DATETIME",
    "BOOLEAN": "BOOLEAN",
    "FLOAT": "FLOAT",
    "REAL": "FLOAT",
    "DOUBLE": "DOUBLE",
}

# 上游视图在前。应用层先将月度销售由子类聚合到品类，再与退货关联。
VIEWS = (
    (
        "dwd_sales",
        "店铺、目录和网站销售明细，远程渠道以账单客户为准",
        """
SELECT 'store' AS channel, ss_sold_date_sk AS sold_date_sk, ss_item_sk AS item_sk,
       ss_customer_sk AS customer_sk, ss_promo_sk AS promo_sk, ss_ticket_number AS order_number,
       ss_quantity AS quantity, ss_sales_price AS sales_price, ss_ext_sales_price AS ext_sales_price,
       ss_net_paid AS net_paid, ss_net_profit AS net_profit
FROM tpcds.store_sales
UNION ALL
SELECT 'catalog', cs_sold_date_sk, cs_item_sk, cs_bill_customer_sk, cs_promo_sk, cs_order_number,
       cs_quantity, cs_sales_price, cs_ext_sales_price, cs_net_paid, cs_net_profit
FROM tpcds.catalog_sales
UNION ALL
SELECT 'web', ws_sold_date_sk, ws_item_sk, ws_bill_customer_sk, ws_promo_sk, ws_order_number,
       ws_quantity, ws_sales_price, ws_ext_sales_price, ws_net_paid, ws_net_profit
FROM tpcds.web_sales
""",
    ),
    (
        "dwd_returns",
        "店铺、目录和网站退货明细，客户为发起退货的一方",
        """
SELECT 'store' AS channel, sr_returned_date_sk AS returned_date_sk, sr_item_sk AS item_sk,
       sr_customer_sk AS customer_sk, sr_ticket_number AS order_number,
       sr_return_quantity AS return_quantity, sr_return_amt AS return_amt, sr_net_loss AS net_loss
FROM tpcds.store_returns
UNION ALL
SELECT 'catalog', cr_returned_date_sk, cr_item_sk, cr_returning_customer_sk, cr_order_number,
       cr_return_quantity, cr_return_amount, cr_net_loss
FROM tpcds.catalog_returns
UNION ALL
SELECT 'web', wr_returned_date_sk, wr_item_sk, wr_returning_customer_sk, wr_order_number,
       wr_return_quantity, wr_return_amt, wr_net_loss
FROM tpcds.web_returns
""",
    ),
    (
        "dws_channel_daily",
        "按销售日与渠道汇总去重订单数、件数、销售额、实付和利润",
        """
SELECT d.d_date, s.channel, COUNT(DISTINCT s.order_number) AS order_count,
       SUM(s.quantity) AS units_sold, SUM(s.ext_sales_price) AS sales_amount,
       SUM(s.net_paid) AS paid_amount, SUM(s.net_profit) AS net_profit
FROM tpcds_dw.dwd_sales s
JOIN tpcds.date_dim d ON d.d_date_sk = s.sold_date_sk
GROUP BY d.d_date, s.channel
""",
    ),
    (
        "dws_category_monthly",
        "按销售年月、商品品类和子类汇总销售额与利润",
        """
SELECT d.d_year, d.d_moy, i.i_category, i.i_class,
       SUM(s.ext_sales_price) AS sales_amount, SUM(s.net_profit) AS net_profit
FROM tpcds_dw.dwd_sales s
JOIN tpcds.date_dim d ON d.d_date_sk = s.sold_date_sk
JOIN tpcds.item i ON i.i_item_sk = s.item_sk
GROUP BY d.d_year, d.d_moy, i.i_category, i.i_class
""",
    ),
    (
        "dws_returns_category_monthly",
        "按退货年月与商品品类汇总退货额和退货件数",
        """
SELECT d.d_year, d.d_moy, i.i_category,
       SUM(r.return_amt) AS return_amount, SUM(r.return_quantity) AS units_returned
FROM tpcds_dw.dwd_returns r
JOIN tpcds.date_dim d ON d.d_date_sk = r.returned_date_sk
JOIN tpcds.item i ON i.i_item_sk = r.item_sk
GROUP BY d.d_year, d.d_moy, i.i_category
""",
    ),
    (
        "ads_category_return_rate",
        "按年月与品类计算当月退货额占销售额的比例，销售额为零时留空",
        """
SELECT COALESCE(s.d_year, r.d_year) AS d_year, COALESCE(s.d_moy, r.d_moy) AS d_moy,
       COALESCE(s.i_category, r.i_category) AS i_category,
       COALESCE(s.sales_amount, 0) AS sales_amount, COALESCE(r.return_amount, 0) AS return_amount,
       COALESCE(r.return_amount, 0) / NULLIF(s.sales_amount, 0) AS return_rate
FROM (
    SELECT d_year, d_moy, i_category, SUM(sales_amount) AS sales_amount
    FROM tpcds_dw.dws_category_monthly
    GROUP BY d_year, d_moy, i_category
) s
FULL OUTER JOIN tpcds_dw.dws_returns_category_monthly r
  ON s.d_year = r.d_year AND s.d_moy = r.d_moy AND s.i_category <=> r.i_category
""",
    ),
    (
        "dws_customer_yearly",
        "按销售年份与客户汇总销售额、去重订单和购买渠道数，附当前地址所在州",
        """
SELECT d.d_year, c.c_customer_sk AS customer_sk, a.ca_state,
       SUM(s.ext_sales_price) AS sales_amount, COUNT(DISTINCT s.channel, s.order_number) AS order_count,
       COUNT(DISTINCT s.channel) AS channel_count
FROM tpcds_dw.dwd_sales s
JOIN tpcds.date_dim d ON d.d_date_sk = s.sold_date_sk
JOIN tpcds.customer c ON c.c_customer_sk = s.customer_sk
LEFT JOIN tpcds.customer_address a ON a.ca_address_sk = c.c_current_addr_sk
GROUP BY d.d_year, c.c_customer_sk, a.ca_state
""",
    ),
    (
        "dws_store_weekly",
        "按销售周与门店汇总销售额和利润，附门店名称与所在州",
        """
SELECT d.d_week_seq, st.s_store_id, st.s_store_name, st.s_state,
       SUM(s.ss_ext_sales_price) AS sales_amount, SUM(s.ss_net_profit) AS net_profit
FROM tpcds.store_sales s
JOIN tpcds.date_dim d ON d.d_date_sk = s.ss_sold_date_sk
JOIN tpcds.store st ON st.s_store_sk = s.ss_store_sk
GROUP BY d.d_week_seq, st.s_store_id, st.s_store_name, st.s_state
""",
    ),
    (
        "dws_inventory_weekly",
        "按库存快照周、仓库与品类计算商品记录的平均在库件数",
        """
SELECT d.d_week_seq, w.w_warehouse_sk, w.w_warehouse_name, i.i_category,
       AVG(inv.inv_quantity_on_hand) AS avg_quantity_on_hand
FROM tpcds.inventory inv
JOIN tpcds.date_dim d ON d.d_date_sk = inv.inv_date_sk
JOIN tpcds.warehouse w ON w.w_warehouse_sk = inv.inv_warehouse_sk
JOIN tpcds.item i ON i.i_item_sk = inv.inv_item_sk
GROUP BY d.d_week_seq, w.w_warehouse_sk, w.w_warehouse_name, i.i_category
""",
    ),
    (
        "ads_promo_effect",
        "按渠道与品类比较促销及非促销的销售额和件数，以命中促销维度为准",
        """
SELECT s.channel, i.i_category,
       SUM(CASE WHEN p.p_promo_sk IS NOT NULL THEN s.ext_sales_price ELSE 0 END) AS promo_sales_amount,
       SUM(CASE WHEN p.p_promo_sk IS NULL THEN s.ext_sales_price ELSE 0 END) AS non_promo_sales_amount,
       SUM(CASE WHEN p.p_promo_sk IS NOT NULL THEN s.quantity ELSE 0 END) AS promo_units,
       SUM(CASE WHEN p.p_promo_sk IS NULL THEN s.quantity ELSE 0 END) AS non_promo_units
FROM tpcds_dw.dwd_sales s
JOIN tpcds.item i ON i.i_item_sk = s.item_sk
LEFT JOIN tpcds.promotion p ON s.promo_sk = p.p_promo_sk
GROUP BY s.channel, i.i_category
""",
    ),
)

# 逐条依据 DuckDB 扩展中随附的 SQL 撰写，保留各查询自己的统计口径。
QUESTIONS = {
    1: ("门店高额退货客户", "2000 年田纳西州的门店里，哪些客户的退货总额超过所在门店客户平均退货额的 120%？"),
    2: (
        "远程渠道同周销售对比",
        "合并网站和目录渠道后，2001 年每周各星期几的销售额是相隔 53 周的 2002 年对应值的多少倍？",
    ),
    3: ("指定厂商十一月品牌销售", "厂商 128 的商品在各年 11 月的店铺销售额按品牌拆分是多少？"),
    4: (
        "目录渠道客户增长领先",
        "将每笔明细的标价总额减去批发成本和折扣，再与其销售额取平均并按年求和后，"
        "哪些客户的目录渠道指标从 2001 年到 2002 年的增幅超过店铺和网站？",
    ),
    5: (
        "分渠道销售和退货汇总",
        "2000 年 8 月 23 日至 9 月 6 日，各渠道及其门店、目录页或站点的销售额、退货额和扣除退货损失后的利润是多少？",
    ),
    6: (
        "高价商品购买记录分布",
        "2001 年 1 月，店铺售出的商品中，现价超过品类平均价 120% 的销售明细按客户所在州计有多少条，"
        "仅列至少 10 条的州？",
    ),
    7: (
        "特定人群的店铺促销购买",
        "2000 年单身且大学学历的男性在店铺购买促销商品，且邮件、活动至少有一种渠道未投放时，各商品的平均件数、"
        "标价、优惠券金额和成交单价是多少？",
    ),
    8: (
        "重点邮区门店利润",
        "1998 年第二季度，门店邮编前两位与指定邮区匹配，且该邮区有超过 10 名优先客户时，各店铺汇总利润是多少？",
    ),
    9: (
        "按销量分档看折扣或实付",
        "店铺销售按单笔件数分成五档后，各档超过各自笔数阈值时的平均明细折扣额是多少，未超过阈值时的平均实付额是多少？",
    ),
    10: (
        "指定县跨渠道购物人群",
        "2002 年 1 至 4 月，指定五个县内既有店铺消费又有网站或目录交易的客户，按性别、婚姻、学历、购买力、"
        "信用和家庭负担分组各有多少人？",
    ),
    11: (
        "网站折后消费增长领先客户",
        "按标价金额减折扣计算消费额，哪些客户 2002 年网站消费额的同比增幅超过其店铺渠道？",
    ),
    12: (
        "网站商品销售额及子类份额",
        "1999 年 2 月 22 日至 3 月 24 日，运动、图书和家居商品的网站销售额及其在同一商品子类中的占比分别是多少？",
    ),
    13: (
        "指定客群店铺销售与批发成本",
        "2001 年符合指定婚姻、学历、家庭负担、成交价、州和利润区间组合的店铺销售，平均件数、平均销售额、"
        "平均及合计批发成本是多少？",
    ),
    14: (
        "跨渠道商品组合表现",
        "1999 至 2001 年在三个渠道都出现过的品牌、子类和品类组合中，"
        "2001 年 11 月按标价计算的销售额超过三年全渠道单条平均值的组合，各有多少销售额和销售明细？",
    ),
    15: (
        "目录销售按邮编汇总",
        "2001 年第二季度，客户住在指定邮区或州，或成交单价超过 500 的目录销售，按客户邮编汇总的成交单价之和是多少？",
    ),
    16: (
        "目录多仓未退货订单",
        "2002 年 2 月 1 日至 4 月 2 日，经威廉森县呼叫中心处理、发往佐治亚州且跨仓未退货的目录订单有多少，"
        "配送成本和净利润是多少？",
    ),
    17: (
        "门店退货与目录复购数量波动",
        "对 2001 年一季度在店铺购买、前三季度退货且同期又在目录购买同一商品的记录，"
        "按商品和门店所在州统计三类件数的样本量、均值、标准差和变异系数分别是多少？",
    ),
    18: (
        "目录女性客群分地区表现",
        "1998 年指定州和出生月份内、账单学历未知的女性客户，其目录销售按商品及国家、州、县汇总后的平均件数、标价、"
        "优惠、成交价、利润、出生年份和受抚养人数是多少？",
    ),
    19: (
        "异邮区顾客的店铺销售",
        "1998 年 11 月，客户与门店邮编前五位不同的购买中，经理 8 负责的商品按品牌和厂商产生多少店铺销售额？",
    ),
    20: (
        "目录商品销售额及子类份额",
        "1999 年 2 月 22 日至 3 月 24 日，运动、图书和家居商品的目录销售额及其在同一商品子类中的占比分别是多少？",
    ),
    21: (
        "指定日期前后的库存稳定性",
        "价格在 0.99 到 1.49 的商品中，"
        "哪些仓库商品在 2000 年 3 月 11 日前后两个统计区间的在库件数总量之比介于三分之二与一点五之间？",
    ),
    22: (
        "库存按商品属性逐级小计",
        "月份序号 1200 至 1211 期间，按商品名、品牌、子类和品类逐级汇总的平均在库件数是多少？",
    ),
    23: (
        "门店高消费客群远程购买",
        "2000 年 2 月，店铺高消费客户在网站和目录购买店铺高频商品时，每位客户各渠道按标价计算的消费额是多少？",
    ),
    24: (
        "桃色商品退货对应实付",
        "在市场 8 中，出生国与现居国家不同且与门店同邮编的退货关联顾客，"
        "哪些人购买桃色商品的实付超过相关整体平均实付的 5%，金额是多少？",
    ),
    25: (
        "门店退货后的目录复购利润",
        "2001 年 4 月店铺售出、4 至 10 月退货且同一客户同期在目录复购的商品，"
        "按商品和门店看销售利润及退货损失各是多少？",
    ),
    26: (
        "特定人群的目录促销购买",
        "2000 年单身且大学学历的男性在目录购买促销商品，且邮件、活动至少有一种渠道未投放时，各商品的平均件数、"
        "标价、优惠券金额和成交单价是多少？",
    ),
    27: (
        "田纳西门店指定客群购买均值",
        "2002 年田纳西州门店中，单身且大学学历的男性买各商品时，平均件数、标价、优惠券金额与成交单价是多少？",
    ),
    28: (
        "分件数区间的店铺标价统计",
        "在六个件数区间内分别筛选符合标价、优惠券额或批发成本条件的明细，各档的平均标价、"
        "有效标价数和不同标价数是多少？",
    ),
    29: (
        "店铺退货与目录复购件数",
        "1999 年 9 月在店铺买入、当年 9 至 12 月退货且同一客户在 1999 至 2001 年从目录复购的商品，各门店的销售、"
        "退货和目录复购件数是多少？",
    ),
    30: (
        "佐治亚州网站高额退货客户",
        "现居佐治亚州的客户中，哪些人在 2002 年的网站退货额高于其退货地址所在州同口径平均退货额的 120%？",
    ),
    31: (
        "县级网站销售连续增长领先",
        "2000 年从一季度到二季度、二季度到三季度，哪些县的网站销售额增长倍数两次都超过当地的店铺渠道？",
    ),
    32: (
        "指定厂商目录高折扣金额",
        "2000 年 1 月 27 日至 4 月 26 日，厂商 977 的目录销售中，"
        "高于同商品同期平均折扣额 130% 的明细折扣额合计是多少？",
    ),
    33: (
        "电子品类厂商跨渠道销售",
        "1998 年 5 月，客户地址时区偏移为 UTC−5 时，经营电子品类的各厂商在店铺、网站、目录合计取得多少销售额？",
    ),
    34: (
        "威廉森县大篮子小票",
        "1999 至 2001 年指定月初或月末，威廉森县门店里有哪些小票有 15 至 20 条明细，且家庭购买力高或未知、"
        "每辆车对应的受抚养人数超过 1.2？",
    ),
    35: (
        "跨渠道客户家庭负担分布",
        "2002 年前三季度，既在店铺购物又通过网站或目录交易的客户，按居住州、性别、"
        "婚姻和家庭负担分组后客群规模及家庭负担统计是多少？",
    ),
    36: (
        "田纳西门店品类利润率排名",
        "2001 年田纳西州门店，按净利润除以销售额计算的总计、品类和子类利润率及各自层级的排名是多少？",
    ),
    37: (
        "有目录销售的在库商品",
        "2000 年 2 月 1 日至 4 月 1 日，指定厂商中有哪些商品现价为 68 至 98、库存记录有 100 至 500 件，"
        "并曾在目录销售？",
    ),
    38: (
        "同日全渠道购买组合数",
        "月份序号 1200 至 1211 期间，按客户姓名和日期去重后，同时出现在店铺、目录和网站三个渠道的组合有多少？",
    ),
    39: (
        "仓库商品库存波动对比",
        "2001 年 1 月与 2 月，哪些仓库商品的在库数量变异系数都超过 1，两个月的均值和变异系数各是多少？",
    ),
    40: (
        "目录扣退款金额的前后对照",
        "现价 0.99 至 1.49 的目录商品，按仓库所在州和商品汇总，"
        "2000 年 3 月 11 日前后各 30 天成交单价减现金退款后的金额是多少？",
    ),
    41: (
        "按厂商商品属性选品",
        "厂商编号在 738 至 778 之间，且同厂商拥有满足指定男装或女装颜色、计量单位、尺寸组合的商品时，"
        "可列出哪些商品名？",
    ),
    42: ("指定经理十一月品类销售", "2000 年 11 月经理 1 负责的各商品品类，在店铺各产生多少销售额？"),
    43: ("门店销售按星期几拆分", "2000 年处于 UTC−5 时区的各门店，周日到周六分别汇总了多少成交单价？"),
    44: (
        "门店单品平均利润两端排名",
        "门店 4 中，平均净利润超过无客户地址记录平均利润 90% 的商品，"
        "按平均净利润从高到低和从低到高各排名前十的是哪些？",
    ),
    45: (
        "网站销售按邮编与城市分布",
        "2001 年第二季度，客户属于指定邮区或购买了指定商品的网站销售，按客户邮编和城市汇总的成交单价之和是多少？",
    ),
    46: (
        "周末交易的异地客户优惠与利润",
        "1999 至 2001 年在 Fairview 或 Midway 周末购物的指定家庭客户中，"
        "当前所在城市与购买时登记城市不同的小票各有多少优惠券金额和净利润？",
    ),
    47: (
        "门店品牌月销售偏离",
        "1999 年按公司、门店、品类和品牌看，哪些月份的店铺销售指标偏离年内月均值超过 10%，其前后相邻月份的值是多少？",
    ),
    48: (
        "限定客群和利润的店铺销量",
        "2000 年符合指定婚姻、学历和成交价区间，同时符合美国指定州与利润区间的店铺交易合计卖了多少件？",
    ),
    49: (
        "大额退货的商品比率排名",
        "2001 年 12 月，按渠道筛选大额退货且销售明细有利润的商品后，"
        "退货件数占比或退货额占实付比例由低到高排前十的是哪些？",
    ),
    50: (
        "门店退货间隔分布",
        "2001 年 8 月退货的店铺明细中，各门店从售出到退货分别落在 30 天以内、31 至 60 天、61 至 90 天、"
        "91 至 120 天和更久的有多少条？",
    ),
    51: (
        "网站累计销售超过门店的商品日",
        "月份序号 1200 至 1211 期间，按商品逐日累计成交单价，在哪些日期网站渠道的累计值高于店铺渠道？",
    ),
    52: ("经理一负责品牌的十一月销售", "2000 年 11 月经理 1 负责的商品，按品牌汇总的店铺销售额是多少？"),
    53: (
        "厂商季度销售异常",
        "月份序号 1200 至 1211 期间，筛选指定品类、子类和品牌后，哪些厂商的店铺季度销售指标偏离季度均值超过 10%？",
    ),
    54: (
        "孕装客群后续门店消费分档",
        "1998 年 12 月在目录或网站购买孕装的客户，随后三个月在同州同县门店的消费额按 50 为一档，每档有多少人？",
    ),
    55: (
        "经理二十八负责品牌的十一月销售",
        "1999 年 11 月经理 28 负责的商品在店铺卖了多少销售额，按品牌从高到低如何排列？",
    ),
    56: (
        "特定颜色商品跨渠道销售",
        "2001 年 2 月，地址时区偏移为 UTC−5 的交易中，指定三种颜色对应的商品在三个渠道合计卖了多少销售额？",
    ),
    57: (
        "呼叫中心目录销售月度偏离",
        "1999 年按呼叫中心、品类和品牌看，目录月度销售指标偏离本年月均值超过 10% 的有哪些，前后相邻月份的值是多少？",
    ),
    58: (
        "三渠道销售额接近的商品",
        "在含 2000 年 1 月 3 日的那一周里，哪些商品的店铺、目录和网站销售额两两相差不超过各自的 10%，"
        "各渠道和均值是多少？",
    ),
    59: (
        "门店同比按星期几对照",
        "月份序号 1212 至 1223 的各门店每周按星期几汇总的成交单价，是相隔 52 周的下一年对应值的多少倍？",
    ),
    60: (
        "音乐商品三渠道销售",
        "1998 年 9 月，客户地址时区偏移为 UTC−5 的交易里，各音乐商品三个渠道合计卖了多少销售额？",
    ),
    61: (
        "珠宝门店促销销售占比",
        "1998 年 11 月，在客户和门店都处于 UTC−5 时区的珠宝交易中，直邮、"
        "电子邮件或电视促销带来的销售额占门店珠宝销售额的多少？",
    ),
    62: (
        "网站订单发货等待分布",
        "发货月份序号 1200 至 1211 期间，按仓库、配送方式和站点分组，"
        "网站销售明细从下单到发货在各等待区间分别有多少条？",
    ),
    63: (
        "商品经理月度店铺销售异常",
        "月份序号 1200 至 1211 期间，筛选指定品类、子类和品牌后，哪些商品经理的店铺月度销售指标偏离其月均值超过 10%？",
    ),
    64: (
        "连续两年门店退货关联表现",
        "对目录退货对应标价额超过退款两倍、且门店购买时的婚姻状态有变化的指定商品，"
        "哪些门店商品组在 2000 年的退货关联明细数不高于 1999 年，两年的成本、标价和券额如何？",
    ),
    65: (
        "门店低销售商品",
        "月份序号 1176 至 1187 期间，哪些商品的店铺销售指标不超过同店各商品平均值的 10%，其现价、"
        "批发成本和品牌是什么？",
    ),
    66: (
        "仓库月度销售与坪效",
        "2001 年指定时段内，对使用 DHL 或 BARIAN 配送的网站及目录交易，各仓库每月的销售金额、"
        "每平方英尺销售金额和实付金额汇总是多少？",
    ),
    67: (
        "门店销售逐级汇总排名",
        "月份序号 1200 至 1211 期间，门店销售按品类、子类、品牌、商品、日期层级和门店逐级小计后，"
        "各品类内金额排前 100 名的是哪些汇总项？",
    ),
    68: (
        "月初交易的异地客户价格与税额",
        "1999 至 2001 年每月头两天在 Fairview 或 Midway 消费的指定家庭客户中，"
        "现居城市与购买时登记城市不同的小票各有多少销售额、税额及标价额？",
    ),
    69: (
        "只在门店购买的人群分布",
        "2001 年第二季度，肯塔基、佐治亚和新墨西哥三州只在门店购物的客户，按性别、婚姻、学历、"
        "购买力与信用分组各有多少人？",
    ),
    70: (
        "门店净利润分州县排名",
        "月份序号 1200 至 1211 期间，门店净利润总计和州、县各级小计是多少，各州及州内各县利润如何排名？",
    ),
    71: (
        "早晚餐时段品牌销售",
        "1999 年 11 月，经理 1 负责的商品在早餐和晚餐时段，按品牌及小时和分钟汇总的三渠道销售额是多少？",
    ),
    72: (
        "目录缺货慢发与促销",
        "1999 年，购买力大于 10000 的离异客户下单后超过五天才发货，且同周库存低于购买件数时，按商品、"
        "仓库和周统计有无促销的明细各多少条？",
    ),
    73: (
        "指定县月初小篮子小票",
        "1999 至 2001 年每月头两天，指定县门店中有哪些小票有 1 至 5 条明细，且家庭购买力高或未知、"
        "每辆车对应受抚养人数超过一人？",
    ),
    74: ("网站实付增长快于门店的客户", "按实付金额衡量，哪些客户 2002 年相对 2001 年的网站渠道增长幅度超过门店渠道？"),
    75: (
        "图书扣退货销量下滑",
        "跨渠道扣减退货后，哪些图书品牌、子类和厂商组合 2002 年销量比 2001 年下滑超过 10%，净件数和净销售额相差多少？",
    ),
    76: (
        "缺失关键键的销售行",
        "店铺缺门店键、网站缺收货客户键、目录缺收货地址键的销售记录，分别按年、季度和品类统计有多少条及多少销售额？",
    ),
    77: (
        "门店呼叫中心与网页经营小计",
        "2000 年 8 月 23 日至 9 月 22 日，按门店、网页和目录呼叫中心汇总后，"
        "各渠道的销售额、退货额和扣退货损失后利润是多少，"
        "其中目录销售与所有发生退货的目录呼叫中心逐一配对计算？",
    ),
    78: (
        "去退货后同客同品渠道比较",
        "2000 年剔除退货后，既有门店又有远程渠道销售的客户和商品组合，门店与远程渠道的件数、"
        "批发成本与成交单价汇总如何比较？",
    ),
    79: (
        "大店周一小票优惠和利润",
        "1999 至 2001 年员工数在 200 至 295 人的门店中，周一到店且有六名受抚养人或至少三辆车的家庭，"
        "各小票优惠和净利润是多少？",
    ),
    80: (
        "非电视促销的销售退货利润",
        "2000 年 8 月 23 日至 9 月 22 日，现价超过 50 且促销未投电视的商品，按渠道和经营单元汇总的销售额、"
        "退货额及扣退货损失后利润是多少？",
    ),
    81: (
        "佐治亚州目录高额退货客户",
        "现居佐治亚州的客户中，哪些人在 2000 年的目录含税退货额超过其退货地址所在州同口径平均值的 120%，"
        "金额及地址是什么？",
    ),
    82: (
        "有门店销售的在库商品",
        "2000 年 5 月 25 日至 7 月 24 日，指定厂商中有哪些现价为 62 至 92、"
        "库存记录有 100 至 500 件且曾在店铺销售的商品？",
    ),
    83: (
        "三渠道商品退货件数对比",
        "在包含 2000 年 6 月 30 日、9 月 27 日和 11 月 17 日的三个周内，三个渠道均有退货的商品，各渠道退货件数、"
        "其占合计的比例除以三后的值和渠道平均退货件数是多少？",
    ),
    84: ("指定城市与收入段的退货画像客户", "Edgewood 指定收入段内，哪些客户的当前人口属性分组曾出现在门店退货记录中？"),
    85: (
        "按网站退货原因看退款与费用",
        "2000 年符合指定退款方与退货方婚姻和学历、成交价、州及利润条件的网站销售，按退货原因统计平均购买件数、"
        "现金退款和退货费用分别是多少？",
    ),
    86: (
        "网站实付按品类子类排名",
        "月份序号 1200 至 1211 期间，网站渠道按总体、品类和子类汇总的实付金额是多少，各品类及品类内各子类如何排名？",
    ),
    87: (
        "单日只在门店购物的姓名组合数",
        "月份序号 1200 至 1211 期间，按客户姓名和日期去重，仅在店铺出现、同日未出现在目录或网站渠道的组合有多少？",
    ),
    88: (
        "门店上午半小时交易明细量",
        "门店 ese 中符合指定受抚养人数和车辆数条件的家庭，从 8 点半到 12 点半各半小时段有多少条销售明细？",
    ),
    89: (
        "门店品牌与子类销售波动",
        "1999 年指定品类和子类的门店销售中，哪些商品子类的月度销售指标偏离同店同品类同品牌月均值超过 10%？",
    ),
    90: (
        "网站早晚交易量比",
        "有六名受抚养人的家庭在字符数介于 5000 至 5200 的页面购物时，"
        "网站 8 点至 10 点前的明细量是 19 点至 21 点前的多少倍？",
    ),
    91: (
        "呼叫中心目录退货损失",
        "1998 年 11 月，在 UTC−7 时区且购买潜力未知的指定婚姻学历客群中，各呼叫中心处理的目录退货净损失是多少？",
    ),
    92: (
        "指定厂商网站高折扣金额",
        "2000 年 1 月 27 日至 4 月 26 日，厂商 350 的网站销售中，"
        "高于同商品同期平均折扣额 130% 的明细折扣额合计是多少？",
    ),
    93: (
        "特定退货原因后的店铺销售净额",
        "对退货原因标为 reason 28 的店铺销售，按客户扣除退货件数后计算的销售额是多少？",
    ),
    94: (
        "网站多仓未退货订单",
        "1999 年 2 月 1 日至 4 月 2 日，网站商家 pri 发往伊利诺伊州且跨仓未退货的订单有多少，配送成本和净利润是多少？",
    ),
    95: (
        "网站多仓已退货订单",
        "1999 年 2 月 1 日至 4 月 2 日，网站商家 pri 发往伊利诺伊州、涉及跨仓且发生退货的订单有多少，"
        "配送成本和净利润是多少？",
    ),
    96: ("晚间特定家庭门店交易量", "门店 ese 在 20 点 30 分到 21 点之间，有七名受抚养人的家庭贡献了多少条销售明细？"),
    97: (
        "门店与目录购买组合重合度",
        "月份序号 1200 至 1211 期间，按客户和商品去重后，仅在门店、仅在目录及两种渠道都购买过的组合分别有多少？",
    ),
    98: (
        "门店商品销售额及子类份额",
        "1999 年 2 月 22 日至 3 月 24 日，运动、图书和家居商品的店铺销售额及其在同一商品子类中的占比分别是多少？",
    ),
    99: (
        "目录订单发货等待分布",
        "发货月份序号 1200 至 1211 期间，按仓库、配送方式和呼叫中心分组，"
        "目录销售明细从下单到发货在各等待区间分别有多少条？",
    ),
}


def _scale(text: str) -> float:
    try:
        sf = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("数据规模必须是大于零的有限数字") from exc
    if not math.isfinite(sf) or sf <= 0:
        raise argparse.ArgumentTypeError("数据规模必须是大于零的有限数字")
    return sf


@contextmanager
def _open_duckdb(sf: float | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
    with closing(duckdb.connect(":memory:")) as conn:
        conn.execute("INSTALL tpcds")
        conn.execute("LOAD tpcds")
        if sf is not None:
            demo.log(f"正在用 DuckDB 生成 TPC-DS 数据，规模为 {sf}")
            conn.execute("CALL dsdgen(sf = ?)", [sf])
        yield conn


def _literal(value) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, datetime):
        value = value.isoformat(sep=" ")
    elif isinstance(value, (date, time)):
        value = value.isoformat()
    return "'" + str(value).replace("\\", "\\\\").replace("'", "''") + "'"


def _identifier(name: str) -> str:
    return "`" + name.replace("`", "``") + "`"


def _starrocks_type(data_type: str, length: int | None, precision: int | None, scale: int | None) -> str:
    base, _, parameters = data_type.upper().partition("(")
    base = base.strip()
    target = TYPE_MAP.get(base)
    if target is None:
        raise ValueError(f"不支持的 DuckDB 类型 {data_type}")
    if base in {"VARCHAR", "CHAR"} and length is None and parameters:
        length = int(parameters.removesuffix(")"))
    if base == "DECIMAL" and (precision is None or scale is None):
        raise ValueError(f"DuckDB 类型 {data_type} 缺少精度或小数位数")
    return target.format(length=length if length is not None else 255, precision=precision, scale=scale)


def _table_ddls(duck: duckdb.DuckDBPyConnection) -> dict[str, str]:
    columns: dict[str, list[tuple[str, str]]] = {name: [] for name in TABLE_COMMENTS}
    metadata = duck.execute(
        "SELECT table_name, column_name, data_type, character_maximum_length, "
        "numeric_precision, numeric_scale, is_nullable FROM information_schema.columns "
        "WHERE table_schema = 'main' ORDER BY table_name, ordinal_position"
    ).fetchall()
    for table, column, dtype, length, precision, scale, nullable in metadata:
        if table not in columns:
            continue
        try:
            column_type = _starrocks_type(dtype, length, precision, scale)
        except ValueError as exc:
            raise ValueError(f"{table}.{column}：{exc}") from exc
        ident = _identifier(column)
        definition = f"{ident} {column_type}"
        if nullable == "NO":
            definition += " NOT NULL"
        comment = FACT_COLUMN_COMMENTS.get(table, {}).get(column.split("_", 1)[-1])
        if comment:
            definition += f" COMMENT {_literal(comment)}"
        columns[table].append((ident, definition))

    ddls = {}
    for table, comment in TABLE_COMMENTS.items():
        if not columns[table]:
            raise ValueError(f"DuckDB 生成结果缺少 {table} 的列定义")
        first_column = columns[table][0][0]
        definitions = ",\n  ".join(definition for _, definition in columns[table])
        ddls[table] = (
            f"CREATE TABLE tpcds.{_identifier(table)} (\n  {definitions}\n) "
            f"DUPLICATE KEY ({first_column})\nCOMMENT {_literal(comment)}\n"
            f'DISTRIBUTED BY HASH({first_column}) BUCKETS 2\nPROPERTIES ("replication_num" = "1")'
        )
    return ddls


def _replace_tables(cur, duck: duckdb.DuckDBPyConnection) -> None:
    ddls = _table_ddls(duck)
    cur.execute("DROP DATABASE IF EXISTS tpcds_dw FORCE")
    cur.execute("DROP DATABASE IF EXISTS tpcds FORCE")
    cur.execute("CREATE DATABASE tpcds")
    for table, ddl in ddls.items():
        cur.execute(ddl)
        duck.execute(f'SELECT * FROM "{table}"')
        count = 0
        while rows := duck.fetchmany(BATCH_SIZE):
            values = ",".join("(" + ",".join(_literal(value) for value in row) + ")" for row in rows)
            cur.execute(f"INSERT INTO tpcds.{_identifier(table)} VALUES {values}")
            count += len(rows)
        demo.log(f"  tpcds.{table}：灌入 {count} 行")


def _replace_views(cur) -> None:
    cur.execute("CREATE DATABASE IF NOT EXISTS tpcds_dw")
    for name, _, _ in reversed(VIEWS):
        cur.execute(f"DROP VIEW IF EXISTS tpcds_dw.{name}")
    for name, comment, sql in VIEWS:
        cur.execute(f"CREATE VIEW tpcds_dw.{name} COMMENT {_literal(comment)} AS {sql.strip()}")


def _data_version(sf: float) -> str:
    return f"{VERSION}:{duckdb.__version__}:{sf}"


def _view_version() -> str:
    definitions = json.dumps(VIEWS, ensure_ascii=False)
    return hashlib.sha256(definitions.encode("utf-8")).hexdigest()[:16]


def _loaded_objects(cur) -> tuple[str, set[str], set[str]]:
    cur.execute(
        "SELECT TABLE_SCHEMA, TABLE_NAME, TABLE_TYPE, TABLE_COMMENT FROM information_schema.tables "
        "WHERE TABLE_SCHEMA IN ('tpcds', 'tpcds_dw')"
    )
    marker = ""
    tables, views = set(), set()
    for database, name, kind, comment in cur.fetchall():
        if database == "tpcds" and kind == "BASE TABLE":
            tables.add(name)
            if name == MARKER_TABLE:
                marker = (comment or "").partition("#")[2]
        elif database == "tpcds_dw" and kind == "VIEW":
            views.add(name)
    return marker, tables, views


def _save_marker(cur, marker: str) -> None:
    comment = _literal(f"{TABLE_COMMENTS[MARKER_TABLE]}#{marker}")
    cur.execute(f"ALTER TABLE tpcds.{MARKER_TABLE} COMMENT = {comment}")


def grant(conn) -> None:
    """给演示库采集和查询账号授予原始表与数仓视图的只读权限。"""
    with conn.cursor() as cur:
        for user in demo.SR_USERS:
            grantee = f"{_literal(user)}@'%'"
            cur.execute(f"GRANT SELECT ON ALL TABLES IN DATABASE tpcds TO USER {grantee}")
            cur.execute(f"GRANT SELECT ON ALL VIEWS IN DATABASE tpcds_dw TO USER {grantee}")


def load(env: dict[str, str], sf: float = DEFAULT_SF, force: bool = False) -> None:
    data_version = _data_version(sf)
    version = f"{data_version}:{_view_version()}"
    with closing(demo.sr_root(env)) as conn, conn.cursor() as cur:
        loaded, tables, views = _loaded_objects(cur)
        same_data = not force and loaded.rpartition(":")[0] == data_version and TABLE_COMMENTS.keys() <= tables
        same_views = loaded == version and all(name in views for name, _, _ in VIEWS)
        if same_data and same_views:
            demo.log(f"TPC-DS 版本 {version} 已灌入，跳过重建")
            grant(conn)
        else:
            if same_data:
                demo.log("TPC-DS 原始表可复用，正在重建数仓视图")
            else:
                with _open_duckdb(sf) as duck:
                    _replace_tables(cur, duck)
            # 原始表灌完后才写入标记。视图阶段中断时，下次可以复用原始表。
            _save_marker(cur, f"{data_version}:pending")
            _replace_views(cur)
            grant(conn)
            _save_marker(cur, version)
            demo.log(f"TPC-DS 版本 {version} 已就绪")

    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"sf": sf, "version": version}, indent=2) + "\n", encoding="utf-8")


def _check_count(cur, name: str, expected: int | None = None) -> bool:
    try:
        cur.execute(f"SELECT COUNT(*) FROM {name}")
        actual = cur.fetchone()[0]
    except MySQLError as exc:
        demo.log(f"  不符  {name}：查询失败，{exc}")
        return False
    if expected is None:
        demo.log(f"  通过  {name}：视图可查询，共 {actual} 行")
        return True
    same = actual == expected
    demo.log(f"  {'通过' if same else '不符'}  {name}：期望 {expected} 行，实际 {actual} 行")
    return same


def check(env: dict[str, str]) -> bool:
    with closing(demo.sr_connect(env, "avelis_reader")) as conn, conn.cursor() as cur:
        marker, _, _ = _loaded_objects(cur)
        try:
            _, _, sf_text, _ = marker.split(":")
            sf = _scale(sf_text)
        except (ValueError, argparse.ArgumentTypeError):
            demo.log("  不符  tpcds.date_dim：缺少有效的灌数规模标记，请先完成 load")
            return False
        expected_version = f"{_data_version(sf)}:{_view_version()}"
        ok = marker == expected_version
        if not ok:
            demo.log(f"  不符  试点版本：期望 {expected_version}，实际 {marker}")
        with _open_duckdb(sf) as duck:
            for table in TABLE_COMMENTS:
                count = duck.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
                ok &= _check_count(cur, f"tpcds.{_identifier(table)}", count)
        for name, _, _ in VIEWS:
            ok &= _check_count(cur, f"tpcds_dw.{name}")
    return ok


def _starrocks_query(sql: str) -> str:
    statements = [statement for statement in sqlglot.parse(sql, read="duckdb") if statement is not None]
    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise ValueError("预期一条查询语句")
    query = statements[0]
    scopes = traverse_scope(query)
    if not scopes:
        raise ValueError("无法识别查询作用域")
    for scope in scopes:
        cte_names = {name.lower() for name in scope.cte_sources}
        for table in scope.tables:
            name = table.name.lower()
            if not table.db and not table.catalog and name in cte_names:
                continue
            if table.catalog or table.db.lower() not in {"", "main", "tpcds"} or name not in TABLE_COMMENTS:
                raise ValueError(f"无法识别的原始表 {table.sql(dialect='duckdb')}")
            table.set("db", exp.to_identifier("tpcds"))
    # 第 72 条把整数加到 DATE 列上，明确按天加算以保留 DuckDB 的口径。
    for addition in list(query.find_all(exp.Add)):
        column, days = addition.this, addition.expression
        if isinstance(column, exp.Column) and column.name.lower() == "d_date" and days.is_int:
            addition.replace(exp.DateAdd(this=column.copy(), expression=days.copy(), unit=exp.Var(this="DAY")))
    return query.sql(dialect="starrocks", pretty=True, unsupported_level=ErrorLevel.RAISE)


def export_vqr(out: Path) -> int:
    with _open_duckdb() as duck:
        queries = dict(duck.execute('SELECT query_nr, "query" FROM tpcds_queries()').fetchall())

    exported = 0
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(("question", "sql", "source", "title", "dialect", "tags"))
        for number, (title, question) in QUESTIONS.items():
            original = queries.get(number)
            if original is None:
                demo.log(f"  跳过 TPC-DS 查询 {number}：扩展未提供该查询")
                continue
            try:
                sql = _starrocks_query(original)
            except (SqlglotError, ValueError) as exc:
                reason = str(exc).partition("\n")[0]
                demo.log(f"  跳过 TPC-DS 查询 {number}：{reason}")
                continue
            writer.writerow((question, sql, f"TPC-DS 查询 {number}", title, "starrocks", "试点;tpcds"))
            exported += 1
    demo.log(f"已导出 {exported} 条 VQR 查询，跳过 {len(QUESTIONS) - exported} 条。文件位于 {out}")
    return exported


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_load = sub.add_parser("load", help="生成并灌入试点数据和视图")
    p_load.add_argument("--sf", type=_scale, default=DEFAULT_SF, help="TPC-DS 生成规模，默认 0.1")
    p_load.add_argument("--force", action="store_true", help="强制重建试点库")
    p_export = sub.add_parser("export-vqr", help="导出 VQR 批量导入 CSV")
    p_export.add_argument("--out", type=Path, required=True, help="CSV 输出路径")
    sub.add_parser("check", help="使用只读账号核对行数并查询视图")
    args = parser.parse_args()
    if args.cmd == "export-vqr":
        raise SystemExit(0 if export_vqr(args.out) else 1)
    env = demo.load_env()
    if args.cmd == "load":
        load(env, args.sf, args.force)
    else:
        raise SystemExit(0 if check(env) else 1)


if __name__ == "__main__":
    main()
