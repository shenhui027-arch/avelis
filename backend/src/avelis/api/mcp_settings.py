"""MCP 模式开关接口（ADR 0023）：所有登录用户可查看开放了哪些工具，只有管理员能切换模式。"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from avelis.api import schemas as S
from avelis.api.deps import current_user, get_session
from avelis.config import get_settings
from avelis.governance import access
from avelis.mcp import modes
from avelis.mcp.auth import TOOL_SCOPES
from avelis.models import User

router = APIRouter(prefix="/api", tags=["MCP"])


def settings_view(session: Session, user: User) -> dict:
    current = modes.load(session)
    return {
        "service_enabled": get_settings().mcp_enabled,
        "modes": current,
        "can_edit": access.is_admin(session, user),
        "tools": [
            {
                "name": name,
                "mode": mode,
                "scope": TOOL_SCOPES[name],
                "read_only": name not in modes.WRITE_TOOLS,
                "enabled": current[mode],
            }
            for name, mode in modes.TOOL_MODES.items()
        ],
    }


@router.get("/mcp/settings", response_model=S.McpSettingsOut)
def get_mcp_settings(user: User = Depends(current_user), session: Session = Depends(get_session)) -> dict:
    return settings_view(session, user)


@router.put("/mcp/settings", response_model=S.McpSettingsOut)
def update_mcp_settings(
    body: S.McpSettingsIn, user: User = Depends(current_user), session: Session = Depends(get_session)
) -> dict:
    modes.update(session, user, body.model_dump(exclude_none=True))
    session.commit()
    return settings_view(session, user)
