"""Folders on disk follow the tree in the database, and files are never lost."""

from __future__ import annotations

import pytest


def path_of(app, asset: str) -> str:
    return app.db.scalar("SELECT local_path FROM assets WHERE id=?", (asset,)).replace("\\", "/")


def exists(app, asset: str) -> bool:
    return app.library.resolve(path_of(app, asset)).exists()


def test_rename_move_and_merge_carry_the_files(app, add):
    cats, lib = app.library.categories, app.library
    a, b = add(1), add(2, category=("Illustrations", "Vintage"))
    root = cats.find("Illustrations")
    editorial, vintage = cats.find("Editorial", root), cats.find("Vintage", root)
    assert path_of(app, a).startswith("Illustrations/Editorial/") and exists(app, a)

    cats.rename(lib, editorial, "Magazine covers")
    assert path_of(app, a).startswith("Illustrations/Magazine-covers/") and exists(app, a)
    cats.move(lib, editorial, cats.find("Graphic-Design"))
    assert path_of(app, a).startswith("Graphic-Design/Magazine-covers/") and exists(app, a)
    cats.merge(lib, editorial, vintage)
    assert path_of(app, a).startswith("Illustrations/Vintage/") and exists(app, a) and exists(app, b)
    with pytest.raises(ValueError):
        cats.get(editorial)


def test_removing_a_folder_keeps_its_images(app, add):
    a = add(1)
    cats = app.library.categories
    cats.delete(app.library, cats.find("Editorial", cats.find("Illustrations")))
    assert path_of(app, a).startswith("Illustrations/") and exists(app, a)


def test_bin_restore_and_delete(app, add):
    a, b = add(1), add(2)
    original = app.library.resolve(path_of(app, a)).read_bytes()
    app.library.trash([a, b])
    assert app.search.browse({}, limit=10)["total"] == 0 and app.search.browse({"trashed": True}, limit=10)["total"] == 2
    app.library.restore([a])
    assert app.library.resolve(path_of(app, a)).read_bytes() == original and path_of(app, a).startswith("Illustrations/Editorial/")
    gone = app.library.resolve(path_of(app, b))
    app.library.purge([a, b])  # only what is in the bin can be deleted
    assert not gone.exists() and exists(app, a) and app.library.get(b) is None


def test_one_file_can_appear_in_several_categories(app, add):
    a = add(1)
    comic = app.library.categories.find("Comic", app.library.categories.find("Illustrations"))
    app.db.execute("INSERT OR IGNORE INTO asset_categories(asset_id, category_id, score) VALUES (?,?,0.5)", (a, comic))
    assert app.search.browse({"category_id": comic}, limit=5)["total"] == 1
    assert sum(1 for p in app.library.root.rglob("*.jpg") if "Illustrations" in p.parts) == 1


def test_the_same_file_is_not_added_twice(app, add):
    assert add(1) == add(1)
    assert app.db.scalar("SELECT COUNT(*) FROM assets") == 1


def test_missing_files_are_noticed_at_start(app, add):
    a = add(1)
    app.library.resolve(path_of(app, a)).unlink()
    assert app.library.reconcile()["missing"] == [a]
