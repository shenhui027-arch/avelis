import re
from pathlib import Path

import yaml

CHART = Path(__file__).resolve().parents[3] / "deploy/helm/avelis"


def test_chart_migrates_before_install_and_upgrade_and_disables_app_migration():
    job = (CHART / "templates/migrate-job.yaml").read_text(encoding="utf-8")
    assert '"helm.sh/hook": pre-install,pre-upgrade' in job
    assert '"helm.sh/hook-delete-policy": before-hook-creation,hook-succeeded' in job
    assert '["python", "-m", "avelis.bootstrap", "migrate"]' in job
    app = (CHART / "templates/app-deployment.yaml").read_text(encoding="utf-8")
    assert re.search(r'- name: AVELIS_AUTO_MIGRATE\s+value: "false"', app)


def test_chart_has_no_default_credentials():
    values = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    assert values["existingSecret"] == ""
    assert values["secrets"] == dict.fromkeys(
        (
            "AVELIS_DATABASE_URL",
            "AVELIS_REDIS_URL",
            "AVELIS_SECRET",
            "AVELIS_INITIAL_ADMIN_PASSWORD",
            "AVELIS_SKILLS_S3_ACCESS_KEY",
            "AVELIS_SKILLS_S3_SECRET_KEY",
        ),
        "",
    )
    assert "password" not in values["config"].lower()
    assert "secret" not in values["config"].lower()
