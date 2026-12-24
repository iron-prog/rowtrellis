import json
from unittest.mock import MagicMock, patch
from uuid import uuid4

from sqlalchemy.exc import OperationalError

from dataguard.cli import main
from dataguard.ingestion.types import IngestionError


def setup_args():
    return [
        "init-dataset",
        "--workspace-slug",
        "w",
        "--workspace-name",
        "Workspace",
        "--supplier-name",
        "Supplier",
        "--dataset-slug",
        "stock",
        "--dataset-name",
        "Stock",
    ]


def test_init_command(capsys):
    engine, ident = MagicMock(), uuid4()
    with (
        patch("dataguard.cli.build_engine", return_value=engine),
        patch("dataguard.cli.database_ready", return_value=True),
        patch("dataguard.cli.init_dataset", return_value=ident),
    ):
        assert main(setup_args()) == 0
    assert json.loads(capsys.readouterr().out)["dataset_id"] == str(ident)
    engine.dispose.assert_called_once()


def test_ingest_and_report_command(tmp_path, capsys):
    engine, ident = MagicMock(), uuid4()
    mapping = tmp_path / "mapping.json"
    mapping.write_text('{"columns":[{"source":"SKU","target":"sku","kind":"string"}]}')
    with (
        patch("dataguard.cli.build_engine", return_value=engine),
        patch("dataguard.cli.database_ready", return_value=True),
        patch("dataguard.cli.ingest", return_value=ident),
        patch("dataguard.cli.report", return_value={"rows": 1}) as report,
    ):
        assert (
            main(
                [
                    "ingest",
                    "--dataset-id",
                    str(ident),
                    "--file",
                    "synthetic.csv",
                    "--mapping",
                    str(mapping),
                    "--feed-mode",
                    "full",
                ]
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out)["rows"] == 1
        assert main(["report", "--submission-id", str(ident), "--include-values"]) == 0
        assert report.call_args.kwargs["include_values"] is True
    mapping.write_text("{}")
    with (
        patch("dataguard.cli.build_engine", return_value=engine),
        patch("dataguard.cli.database_ready", return_value=True),
    ):
        assert (
            main(
                [
                    "ingest",
                    "--dataset-id",
                    str(ident),
                    "--file",
                    "synthetic.csv",
                    "--mapping",
                    str(mapping),
                    "--feed-mode",
                    "full",
                ]
            )
            == 1
        )
    assert json.loads(capsys.readouterr().err)["error"] == "invalid_mapping"


def test_cli_errors_are_json(capsys):
    engine = MagicMock()
    with (
        patch("dataguard.cli.build_engine", return_value=engine),
        patch("dataguard.cli.database_ready", return_value=False),
    ):
        assert main(setup_args()) == 1
    assert json.loads(capsys.readouterr().err)["error"] == "database_not_ready"
    with (
        patch("dataguard.cli.build_engine", return_value=engine),
        patch("dataguard.cli.database_ready", return_value=True),
        patch("dataguard.cli.init_dataset", side_effect=IngestionError("test", "Safe", 2)),
    ):
        assert main(setup_args()) == 1
    assert json.loads(capsys.readouterr().err)["source_row"] == 2
    with patch(
        "dataguard.cli.build_engine",
        side_effect=OperationalError("select", {}, Exception("secret")),
    ):
        assert main(setup_args()) == 1
    assert "secret" not in capsys.readouterr().err
