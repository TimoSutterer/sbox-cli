import datetime
import json
import subprocess

import pytest

from sbox_cli import cli


def test_parse_args_without_arguments_enters_existing_sandbox():
    assert cli.parse_args([]) == {
        "mode": "enter",
        "docker_opts": [],
        "sbox_name": None,
        "sbox_ro": False,
        "sbox_worktree": None,
        "image": None,
        "cmd": [],
    }


def test_parse_args_ls_mode():
    assert cli.parse_args(["ls"])["mode"] == "ls"


def test_parse_args_create_mode_with_sbox_and_docker_options():
    assert cli.parse_args(
        [
            "--sbox-ro",
            "--sbox-worktree",
            "feature-auth",
            "--sbox-name=auth-agent",
            "-p",
            "127.0.0.1:8000:8000",
            "python:3.12",
            "bash",
        ],
    ) == {
        "mode": "create",
        "docker_opts": ["-p", "127.0.0.1:8000:8000"],
        "sbox_name": "auth-agent",
        "sbox_ro": True,
        "sbox_worktree": "feature-auth",
        "image": "python:3.12",
        "cmd": ["bash"],
    }


def test_parse_args_requires_image_for_create_mode():
    with pytest.raises(SystemExit) as error:
        cli.parse_args(["--sbox-ro"])

    assert error.value.code == 2


def test_parse_args_rejects_unknown_sbox_options():
    with pytest.raises(SystemExit) as error:
        cli.parse_args(["--sbox-unknown", "python:3.12"])

    assert error.value.code == 2


def test_sanitize_helpers_make_docker_safe_components():
    assert cli.sanitize_component("Feature/Auth!", "fallback") == "feature-auth"
    assert cli.sanitize_component("!!!", "fallback") == "fallback"
    assert cli.sanitize_image("ghcr.io/acme/app:latest") == "ghcr.io-acme-app-latest"
    assert (
        cli.sanitize_hostname("sbox_repo.branch__python:3.12")
        == "sbox-repo-branch-python-3-12"
    )


def test_generated_name_uses_project_image_branch_and_time():
    context = {
        "repo_or_dir": "shop-api",
        "branch": "feature-auth",
    }

    assert (
        cli.generated_name(
            context,
            "python:3.12",
            datetime.datetime(2026, 6, 7, 9, 5, 3),
        )
        == "sbox-shop-api.feature-auth__python-3.12-20260607-090503"
    )


class FakeDocker:
    """Stand in for the ``docker`` commands sbox runs; pass the rest through.

    Containers live in ``containers``, a dict from name to labels.
    """

    def __init__(self, real_run):
        self.real_run = real_run
        self.containers = {}

    def __call__(self, args, *, capture=False, check=True, cwd=None):
        if args[0] != "docker":
            return self.real_run(args, capture=capture, check=check, cwd=cwd)
        if args[1:3] == ["container", "inspect"]:
            return self.inspect(args, args[3])
        if args[1] == "ps":
            return self.ps(args)
        if args[1] == "run":
            return self.create(args)
        raise AssertionError(f"unexpected docker command: {args}")

    def inspect(self, args, name):
        if name not in self.containers:
            return subprocess.CompletedProcess(args, 1, "[]", "")
        data = [{"Config": {"Labels": self.containers[name]}}]
        return subprocess.CompletedProcess(args, 0, json.dumps(data), "")

    def ps(self, args):
        rows = [
            json.dumps({"Names": name, "State": "exited", "Status": "Exited"})
            for name in self.containers
        ]
        return subprocess.CompletedProcess(args, 0, "\n".join(rows), "")

    def create(self, args):
        labels = dict(
            args[i + 1].split("=", 1) for i, arg in enumerate(args) if arg == "--label"
        )
        self.containers[args[args.index("--name") + 1]] = labels
        return subprocess.CompletedProcess(args, 0)


def test_two_sandboxes_in_one_folder_on_one_day_get_different_names(
    monkeypatch,
    tmp_path,
):
    docker = FakeDocker(cli.run)
    clock = [None]
    prompts = []

    def approve(prompt):
        prompts.append(prompt)
        clock[0] = datetime.datetime(2026, 6, 7, 17, 42, 11)
        return "y"

    monkeypatch.setattr(cli, "run", docker)
    monkeypatch.setattr(cli, "now", lambda: clock[0])
    monkeypatch.setattr("builtins.input", approve)
    monkeypatch.chdir(tmp_path)
    folder = cli.sanitize_component(tmp_path.name, "dir")

    clock[0] = datetime.datetime(2026, 6, 7, 9, 5, 3)
    cli.create_sandbox(cli.parse_args(["python:3.12"]))
    assert prompts == []
    clock[0] = datetime.datetime(2026, 6, 7, 17, 42, 9)
    cli.create_sandbox(cli.parse_args(["python:3.12"]))

    assert prompts == ["create a new sandbox anyway? [y/N] "]
    assert {
        name: labels["sbox.created_date"] for name, labels in docker.containers.items()
    } == {
        f"sbox-{folder}__python-3.12-20260607-090503": "20260607",
        f"sbox-{folder}__python-3.12-20260607-174211": "20260607",
    }
