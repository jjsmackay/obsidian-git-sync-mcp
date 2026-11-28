"""Test fixtures for the git-sync extension.

Mirrors the upstream ``tests/conftest.py``: the upstream config reads ``VAULT_PATH``
at import, so tests set the env var AND patch the already-imported module attribute
to point at a temp vault. Our ``config.is_enabled()`` / ``validate_gitsync()`` read
``VAULT_GIT_ENABLED`` and ``VAULT_PATH`` live, so monkeypatching covers both.
"""

from pathlib import Path

import pytest

from _helpers import git as _git


@pytest.fixture(autouse=True)
def hermetic_git(monkeypatch):
    """Keep the host's git config out of the tests.

    Ignores global and system config, and turns off git's guess of an identity
    from the user name and hostname. Without this the suite passed on a dev box
    and failed on a CI runner whose hostname gives git no email to guess.
    """
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.useConfigOnly")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "true")


@pytest.fixture
def vault_dir(tmp_path, monkeypatch):
    """A temp vault directory wired into the upstream config (NOT a git repo)."""
    vault = tmp_path / "test-vault"
    vault.mkdir()
    (vault / "test-note.md").write_text("---\nstatus: active\n---\n\nbody\n")

    monkeypatch.setenv("VAULT_PATH", str(vault))
    monkeypatch.setenv("VAULT_MCP_TOKEN", "test-token-12345")

    import obsidian_vault_mcp.config as upstream_config
    monkeypatch.setattr(upstream_config, "VAULT_PATH", Path(str(vault)))

    yield vault


@pytest.fixture
def git_vault_dir(vault_dir):
    """The temp vault, ``git init``'d so it is a valid git working tree."""
    import subprocess

    subprocess.run(
        ["git", "init"], cwd=vault_dir, check=True,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    yield vault_dir


@pytest.fixture
def git_remote_vault(vault_dir, tmp_path):
    """A git working tree at VAULT_PATH with a bare ``origin`` it can push to.

    Returns ``(vault, bare)``. The vault has a committer identity (so commits work
    in CI-like envs), an initial commit, a bare repo wired as ``origin``, and an
    initial push so ``origin/<branch>`` exists for the worker to rebase onto.
    """
    bare = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", str(bare))

    _git(vault_dir, "init")
    _git(vault_dir, "config", "user.name", "Test Committer")
    _git(vault_dir, "config", "user.email", "test@example.com")
    # Deterministic branch name regardless of the host's init.defaultBranch.
    _git(vault_dir, "checkout", "-B", "main")
    _git(vault_dir, "add", "-A")
    _git(vault_dir, "commit", "-m", "initial")
    _git(vault_dir, "remote", "add", "origin", str(bare))
    _git(vault_dir, "push", "-u", "origin", "main")

    yield vault_dir, bare


@pytest.fixture
def gitsync_disabled(monkeypatch):
    """Force the extension's enable flag to the disabled (default) state."""
    monkeypatch.delenv("VAULT_GIT_ENABLED", raising=False)
    import obsidian_git_sync.config as gs_config
    monkeypatch.setattr(gs_config, "VAULT_GIT_ENABLED", "")


@pytest.fixture
def gitsync_enabled(monkeypatch):
    """Force the extension's enable flag on, in commit-only mode (no remote).

    Defaults REMOTE to "" so a bare ``git_vault_dir`` (which has no ``origin``)
    validates -- tests that exercise pushing wire up a remote and override
    ``VAULT_GIT_REMOTE`` back to "origin" themselves (see ``git_remote_vault``).
    """
    monkeypatch.setenv("VAULT_GIT_ENABLED", "true")
    import obsidian_git_sync.config as gs_config
    monkeypatch.setattr(gs_config, "VAULT_GIT_ENABLED", "true")
    monkeypatch.setattr(gs_config, "VAULT_GIT_REMOTE", "")
    # Identity via the product's own setting, as a deployment supplies it, so
    # validate_gitsync() doesn't fall back to the host's git identity.
    monkeypatch.setattr(gs_config, "VAULT_GIT_GIT_AUTHOR_NAME", "Test Bot")
    monkeypatch.setattr(gs_config, "VAULT_GIT_GIT_AUTHOR_EMAIL", "bot@example.com")


@pytest.fixture
def fast_worker_shutdown(monkeypatch):
    """Short push debounce so ``shutdown()``'s join doesn't wait out the 10s default."""
    import obsidian_git_sync.config as gs_config
    monkeypatch.setattr(gs_config, "VAULT_GIT_PUSH_DEBOUNCE", "0.05")


@pytest.fixture(autouse=True)
def stamping_disabled_by_default(monkeypatch):
    """Disable frontmatter stamping unless a test opts in.

    Stamping defaults ON in production, but most worker tests assert byte-exact
    file/commit content unrelated to timestamps; leaving stamping on would inject
    frontmatter into their .md fixtures. Tests that exercise stamping re-enable it
    by setting ``config.VAULT_GIT_STAMP`` to a truthy value themselves.
    """
    import obsidian_git_sync.config as gs_config
    monkeypatch.setattr(gs_config, "VAULT_GIT_STAMP", "false")


@pytest.fixture(autouse=True)
def no_extra_extensions(monkeypatch):
    """Declare no additional extensions unless a test opts in.

    ``extension_hosting.VAULT_MCP_EXTENSIONS`` is read from the real environment
    at import, so an operator who has it set would otherwise leak their
    extensions into tests that assert the exact list handed to ``serve()``.
    """
    import obsidian_git_sync.extension_hosting as hosting
    monkeypatch.setattr(hosting, "VAULT_MCP_EXTENSIONS", "")


@pytest.fixture(autouse=True)
def reset_write_listeners():
    """Reset the upstream write-listener module-global between tests.

    ``write_events._write_listeners`` is a process-global list: each enabled
    extension appends to it, so without a reset registrations leak across tests
    and one test's listener fires during another's writes.
    """
    import obsidian_vault_mcp.write_events as write_events
    saved = list(write_events._write_listeners)
    write_events._write_listeners.clear()
    yield
    write_events._write_listeners[:] = saved


@pytest.fixture(autouse=True)
def push_state_in_tmp(tmp_path, monkeypatch):
    """Point the push-state record at a per-test path, never the real /tmp one.

    ``GitWorker.from_config`` (and so every extension test) writes or clears it.
    """
    import obsidian_git_sync.config as gs_config
    path = tmp_path / "push-state" / "push-state.json"
    monkeypatch.setattr(gs_config, "PUSH_STATE_PATH", path)
    return path
