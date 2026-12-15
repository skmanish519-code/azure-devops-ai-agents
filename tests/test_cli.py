import pytest

from devops_agents.cli import main


@pytest.mark.parametrize(
    "command,expected",
    [
        ("terraform-review", "Block"),
        ("aks-troubleshoot", "OOMKilled"),
        ("cost-report", "Weekly Azure cost report"),
    ],
)
def test_demo_runs(command, expected, capsys, tmp_path):
    out = tmp_path / "report.md"
    assert main([command, "--demo", "-q", "-o", str(out)]) == 0
    printed = capsys.readouterr().out
    assert expected in printed
    assert "nothing was changed" in out.read_text(encoding="utf-8")


def test_fail_on_high_gates(capsys):
    assert main(["terraform-review", "--demo", "-q", "--fail-on", "high"]) == 2


def test_aks_question_focus(capsys):
    main(["aks-troubleshoot", "--demo", "-q", "Why is fraud-scorer not ready?"])
    out = capsys.readouterr().out
    assert "fraud-scorer" in out and "ledger-worker`: Image" not in out


def test_missing_inputs():
    with pytest.raises(SystemExit):
        main(["terraform-review"])


def test_demo_on_own_plan_says_rule_based(capsys, samples):
    plan = samples / "terraform" / "plan.json"
    assert main(["terraform-review", "--demo", "-q", "--plan", str(plan)]) == 0
    out = capsys.readouterr().out
    assert "Rule-based review without a model" in out
    assert "sample data" not in out
