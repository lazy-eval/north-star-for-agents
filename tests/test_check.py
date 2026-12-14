"""Each test copies the sample warehouse into a fresh git repo, makes one change, and checks the verdict."""
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "review"))
import check  # noqa: E402


def git(repo, *args):
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    for item in ["north_star.yaml", "NORTH_STAR.md", "models"]:
        src = ROOT / item
        (shutil.copytree if src.is_dir() else shutil.copy)(src, tmp_path / item)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com", "add", ".")
    git(tmp_path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "base")
    return tmp_path


def run(repo):
    changes, old = check.git_changes(repo, "HEAD")
    return check.evaluate(repo, changes, old)


def edit_schema(repo, rel, fn):
    path = repo / rel
    data = yaml.safe_load(path.read_text())
    fn({m["name"]: m for m in data["models"]})
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def test_small_change_is_approved(repo):
    p = repo / "models/core/fct_orders.sql"
    p.write_text(p.read_text() + "-- tidy comment\n")
    r = run(repo)
    assert r.verdict == "APPROVE", check.report(r)
    assert r.changed_models == ["fct_orders"]


def test_new_column_with_docs_only_is_approved(repo):
    edit_schema(repo, "models/core/schema.yml",
                lambda m: m["dim_customers"]["columns"].append({"name": "signup_channel"}))
    r = run(repo)
    assert r.verdict == "APPROVE", check.report(r)
    assert r.changed_models == ["dim_customers"]  # fct_orders is in the same file but did not change


def test_pii_outside_restricted_is_blocked(repo):
    edit_schema(repo, "models/core/schema.yml",
                lambda m: m["fct_orders"]["columns"].append({"name": "customer_email", "tags": ["pii"]}))
    r = run(repo)
    assert r.verdict == "BLOCK"
    assert any(f.rule == "invariant_pii" for f in r.findings)


def test_dropping_the_contract_is_blocked(repo):
    edit_schema(repo, "models/core/schema.yml", lambda m: m["fct_orders"].pop("config"))
    r = run(repo)
    assert r.verdict == "BLOCK"
    assert any("contract" in f.message for f in r.findings)


def test_dropping_a_key_test_is_blocked(repo):
    edit_schema(repo, "models/core/schema.yml",
                lambda m: m["fct_orders"]["columns"][0].update(data_tests=["not_null"]))
    r = run(repo)
    assert r.verdict == "BLOCK"
    assert any("unique" in f.message for f in r.findings)


def test_model_without_schema_entry_is_blocked(repo):
    (repo / "models/core/fct_refunds.sql").write_text("select * from {{ source('shop', 'refunds') }}\n")
    r = run(repo)
    assert r.verdict == "BLOCK"
    assert any("fct_refunds" in f.message for f in r.findings)


def test_experimental_model_is_a_non_goal(repo):
    (repo / "models/experimental").mkdir()
    (repo / "models/experimental/try_this.sql").write_text("select 1 as id\n")
    r = run(repo)
    assert r.verdict == "BLOCK"
    assert any(f.rule == "non_goal" for f in r.findings)


def test_streaming_keyword_is_a_non_goal(repo):
    p = repo / "models/core/fct_orders.sql"
    p.write_text(p.read_text() + "-- TODO: switch to streaming ingestion\n")
    r = run(repo)
    assert r.verdict == "BLOCK"


def test_finance_change_needs_a_person(repo):
    p = repo / "models/finance/fct_daily_revenue.sql"
    p.write_text(p.read_text() + "-- round revenue\n")
    r = run(repo)
    assert r.verdict == "HUMAN"
    assert any(f.rule == "needs_human" for f in r.findings)


def test_changing_the_north_star_needs_a_person(repo):
    p = repo / "north_star.yaml"
    p.write_text(p.read_text().replace("max_changed_lines: 200", "max_changed_lines: 2000"))
    r = run(repo)
    assert r.verdict == "HUMAN"


def test_large_change_needs_a_person(repo):
    p = repo / "models/core/fct_orders.sql"
    p.write_text(p.read_text() + "".join(f"-- line {i}\n" for i in range(250)))
    r = run(repo)
    assert r.verdict == "HUMAN"
    assert any(f.rule == "size" for f in r.findings)


def test_touching_too_many_models_hits_the_stop_rule(repo):
    for name in ["fct_orders", "dim_customers"]:
        p = repo / f"models/core/{name}.sql"
        p.write_text(p.read_text() + "-- x\n")
    p = repo / "models/finance/fct_daily_revenue.sql"
    p.write_text(p.read_text() + "-- x\n")
    (repo / "models/core/dim_products.sql").write_text("select 1 as product_id\n")
    # give the new model a proper entry, so only the stop rule decides
    path = repo / "models/core/schema.yml"
    data = yaml.safe_load(path.read_text())
    data["models"].append({"name": "dim_products", "config": {"schema": "core", "contract": {"enforced": True}},
                           "meta": {"owner": "data-core"},
                           "columns": [{"name": "product_id", "data_tests": ["unique", "not_null"]}]})
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    r = run(repo)
    assert len(r.changed_models) == 4
    assert any(f.rule == "stop" for f in r.findings)
    assert r.verdict == "HUMAN"


def test_cli_files_mode_exit_codes(repo):
    ok = subprocess.run([sys.executable, str(ROOT / "review/check.py"), "--root", str(repo),
                         "--files", "models/core/fct_orders.sql", "--lines", "4"], capture_output=True, text=True)
    assert ok.returncode == 0 and "APPROVE" in ok.stdout
    (repo / "models/experimental").mkdir()
    (repo / "models/experimental/x.sql").write_text("select 1\n")
    bad = subprocess.run([sys.executable, str(ROOT / "review/check.py"), "--root", str(repo),
                          "--files", "models/experimental/x.sql"], capture_output=True, text=True)
    assert bad.returncode == 2 and "BLOCK" in bad.stdout
