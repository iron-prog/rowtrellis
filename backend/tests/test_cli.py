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


def test_contract_validation_commands(tmp_path, capsys):
    engine, dataset, contract, submission, run = MagicMock(), uuid4(), uuid4(), uuid4(), uuid4()
    document = tmp_path / "contract.json"
    document.write_text(
        '{"schema_version":1,"fields":[{"name":"sku","kind":"string"}],"primary_key":["sku"]}'
    )
    args = ["publish-contract", "--dataset-id", str(dataset), "--file", str(document)]
    with (
        patch("dataguard.cli.build_engine", return_value=engine),
        patch("dataguard.cli.database_ready", return_value=True),
        patch(
            "dataguard.cli.publish_contract", return_value={"contract_id": str(contract)}
        ) as publish,
        patch("dataguard.cli.validate_submission", return_value=run) as execute,
        patch("dataguard.cli.validation_report", return_value={"outcome": "block"}) as report,
    ):
        assert main(args) == 0
        assert json.loads(capsys.readouterr().out)["contract_id"] == str(contract)
        assert publish.call_args.args[1] == dataset
        assert (
            main(["validate", "--submission-id", str(submission), "--contract-id", str(contract)])
            == 0
        )
        assert execute.call_args.args[1:] == (submission, contract)
        assert json.loads(capsys.readouterr().out)["outcome"] == "block"
        assert main(["validation-report", "--run-id", str(run)]) == 0
        assert report.call_args.args[1] == run
        document.write_text('{"private":"DO_NOT_PRINT"}')
        assert main(args) == 1
        error = capsys.readouterr().err
        assert json.loads(error)["error"] == "invalid_contract"
        assert "DO_NOT_PRINT" not in error


def test_comparison_commands(capsys):
    engine, run, ident, reference = MagicMock(), uuid4(), uuid4(), uuid4()
    with (
        patch("dataguard.cli.build_engine", return_value=engine),
        patch("dataguard.cli.database_ready", return_value=True),
        patch("dataguard.cli.create_comparison", return_value=ident) as create,
        patch(
            "dataguard.cli.comparison_report", return_value={"comparison_id": str(ident)}
        ) as report,
    ):
        assert main(["compare", "--run-id", str(run), "--reference-id", str(reference)]) == 0
        assert create.call_args.args[1] == run
        assert create.call_args.kwargs["reference_id"] == reference
        assert json.loads(capsys.readouterr().out)["comparison_id"] == str(ident)
        assert main(["comparison-report", "--comparison-id", str(ident), "--include-values"]) == 0
        assert report.call_args.kwargs["include_values"] is True
