"""A folder built elsewhere is put into a workspace's storage file by file.

Every file arrives byte for byte at the same relative path, and the caller is
told which files were left out.
"""
from types import SimpleNamespace

from backend.workspace import WorkspaceStorage
from backend.workspace.seed import upload_dir_to_workspace


def _folder(tmp_path):
    src = tmp_path / "built"
    (src / "scenarios").mkdir(parents=True)
    (src / "ingestion" / "input").mkdir(parents=True)
    (src / "ontology_extensions").mkdir()
    (src / "scenarios" / "baseline.ttl").write_bytes(b"<a> <b> <c> .\r\n")
    (src / "ingestion" / "input" / "pumps.xlsx").write_bytes(bytes(range(256)))
    (src / "ingestion" / "input" / "notes.dat").write_bytes(b"\xff\xfe not utf-8")
    (src / "ontology_extensions" / "pumps.ttl").write_bytes(b"<p> a <q> .\n")
    (src / ".gitkeep").write_bytes(b"")
    return src


def _workspace(tmp_path):
    root = tmp_path / "store"
    root.mkdir()
    return SimpleNamespace(id="invented", storage=WorkspaceStorage.local(str(root))), root


def test_every_file_arrives_byte_for_byte_at_its_path(tmp_path):
    src = _folder(tmp_path)
    ctx, root = _workspace(tmp_path)
    sent = upload_dir_to_workspace(ctx, src, remap=False, skip_filenames=(".gitkeep",))
    assert sent["skipped"] == [".gitkeep"]
    assert sent["total"] == 4
    for path in (p for p in src.rglob("*") if p.is_file() and p.name != ".gitkeep"):
        rel = path.relative_to(src)
        assert (root / rel).read_bytes() == path.read_bytes(), rel


def test_folders_of_the_older_layout_get_their_current_name(tmp_path):
    src = _folder(tmp_path)
    ctx, root = _workspace(tmp_path)
    upload_dir_to_workspace(ctx, src, skip_filenames=(".gitkeep",))
    assert (root / "ontology" / "extensions" / "pumps.ttl").read_bytes() == b"<p> a <q> .\n"
    assert not (root / "ontology_extensions").exists()
