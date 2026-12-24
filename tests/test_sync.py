"""Synchronisation against a real git repository on disk."""

import json
import subprocess

import pytest

from muse.github.export import commit_message
from muse.github.git import Git, GitError
from muse.github.scan import problems


def git(folder, *args):
    return subprocess.run(["git", *args], cwd=folder, capture_output=True, text=True, encoding="utf-8", check=True).stdout


@pytest.fixture
def remote(tmp_path, app):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--quiet", "--bare", "--initial-branch=main", str(bare)], check=True)
    app.store.update({"github": {"remote_url": str(bare)}})
    return bare


def files(remote):
    return set(git(remote, "ls-tree", "-r", "--name-only", "main").split())


async def test_metadata_only_by_default(app, add, remote):
    a = add(1)
    result = await app.sync.run()
    assert result["status"] == "pushed", result
    assert files(remote) == {"README.md", "Muse-Library/Library-Index.json", f"Muse-Library/Metadata/{a}.json"}
    assert git(remote, "log", "-1", "--format=%s", "main").strip() == "Added 1 editorial illustration."
    assert (await app.sync.run())["status"] == "unchanged"


async def test_images_follow_permission(app, add, remote):
    free, closed = add(1, license="CC BY 4.0"), add(2, license="All rights reserved")
    app.store.update({"github": {"mode": "full"}})
    await app.sync.run()
    have = files(remote)
    assert f"Muse-Library/{app.library.get(free)['local_path']}" in have and f"Muse-Library/Thumbnails/{free}.webp" in have
    assert not any(closed in f for f in have if "Metadata" not in f) and f"Muse-Library/{app.library.get(closed)['local_path']}" not in have
    record = json.loads(git(remote, "show", f"main:Muse-Library/Metadata/{closed}.json"))
    assert record["in_repository"] is None and record["license"] == "All rights reserved" and "note" not in record
    # The user's own decision wins in both directions, and withdrawing it removes the file.
    app.db.update("assets", free, sync_override=0)
    await app.sync.run()
    assert not any(f.endswith(".webp") for f in files(remote))


async def test_remote_edits_are_not_overwritten_silently(app, add, remote, tmp_path):
    a = add(1)
    await app.sync.run()
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "--quiet", str(remote), str(other)], check=True)
    path = other / f"Muse-Library/Metadata/{a}.json"
    path.write_text(path.read_text("utf-8").replace("Picture 1", "Edited elsewhere"), "utf-8")
    (other / "notes.md").write_text("mine", "utf-8")
    git(other, "add", "-A")
    git(other, "-c", "user.name=x", "-c", "user.email=x@y", "commit", "-qm", "edit")
    git(other, "push", "-q")
    add(2)
    result = await app.sync.run()
    assert result["status"] == "conflict" and app.sync.status()["conflict"] == [f"Muse-Library/Metadata/{a}.json"]
    assert "Edited elsewhere" in git(remote, "show", f"main:Muse-Library/Metadata/{a}.json")
    assert (await app.sync.run("remote"))["status"] == "pushed"
    assert "Edited elsewhere" in git(remote, "show", f"main:Muse-Library/Metadata/{a}.json")
    assert len(files(remote)) == 5 and "notes.md" in files(remote)
    assert (await app.sync.run())["status"] == "unchanged"


async def test_failed_push_is_kept_and_sent_later(app, add, remote, tmp_path):
    add(1)
    await app.sync.run()
    moved = tmp_path / "away.git"
    add(2)
    remote.rename(moved)
    assert (await app.sync.run())["status"] == "failed"
    moved.rename(remote)
    result = await app.sync.run()
    assert result["status"] == "pushed" and result["images"] == 1


async def test_removed_images_leave_the_repository(app, add, remote):
    a, b = add(1), add(2)
    await app.sync.run()
    app.library.trash([a])
    await app.sync.run()
    assert f"Muse-Library/Metadata/{a}.json" not in files(remote) and f"Muse-Library/Metadata/{b}.json" in files(remote)
    assert "Removed 1 image." in git(remote, "log", "-1", "--format=%s", "main")


async def test_lfs(app, add, remote):
    add(1)
    app.store.update({"github": {"mode": "full", "use_lfs": True}})
    result = await app.sync.run()
    assert result["status"] == "pushed", result
    image = next(f for f in files(remote) if f.endswith(".jpg"))
    assert git(remote, "show", f"main:{image}").startswith("version https://git-lfs")


def test_nothing_private_leaves(tmp_path, isolated):
    isolated["pexels_key"] = "abcdef1234567890"
    cases = {"a.json": '{"t": "ghp_' + "a" * 36 + '"}', "b.json": '{"k": "abcdef1234567890"}', "c.db": "x", "d.md": "fine",
             "e.json": "-----BEGIN PRIVATE KEY-----"}
    for name, text in cases.items():
        (tmp_path / name).write_text(text)
    found = " ".join(problems(tmp_path, list(cases)))
    assert all(f"{n}:" in found for n in ("a.json", "b.json", "c.db", "e.json")) and "d.md" not in found
    assert "abcdef1234567890" not in found


async def test_token_is_not_on_the_command_line(tmp_path):
    g = Git(tmp_path, "secret-token-value")
    assert "secret-token-value" not in str(g._env())  # only the encoded header is there
    assert any("AUTHORIZATION: basic" in v for v in g._env().values())
    with pytest.raises(GitError) as err:
        await g.run("clone", "https://user:pw@127.0.0.1:1/x.git")
    assert "pw@" not in str(err.value)


def test_commit_message():
    recs = [{"category": "Illustrations", "subcategory": "Editorial"}] * 85 + [{"category": "Photography", "subcategory": "Cinematic"}] * 42
    assert commit_message(recs, 0, 0) == "Added 85 editorial illustrations and 42 cinematic photography references."
    assert commit_message([], 2, 0) == "Removed 2 images."


async def test_folder_object_store(app, add, remote, tmp_path):
    a, _ = add(1), add(2, license="CC BY-NC 4.0")
    store = tmp_path / "store"
    store.mkdir()
    app.store.update({"object_store": {"kind": "folder", "folder": str(store)}})
    await app.sync.run()
    stored = [p for p in store.rglob("*") if p.is_file()]
    assert len(stored) == 1
    record = json.loads(git(remote, "show", f"main:Muse-Library/Metadata/{a}.json"))
    assert (store / record["object_key"]).read_bytes() == app.library.resolve(app.library.get(a)["local_path"]).read_bytes()


def test_s3_signature(app, isolated):
    """The worked example "GET Bucket Lifecycle" from Amazon's Signature Version 4 documentation."""
    from muse.config import ObjectStoreSettings
    from muse.github.objects import S3Store

    isolated.update(s3_access_key="AKIAIOSFODNN7EXAMPLE", s3_secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
    s = S3Store(ObjectStoreSettings(kind="s3", endpoint="https://s3.amazonaws.com", bucket="examplebucket"), app.net)
    empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    h = s.sign("GET", "https://examplebucket.s3.amazonaws.com/?lifecycle=", empty, now=1369353600)
    assert h["Authorization"].endswith("Signature=fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543")
