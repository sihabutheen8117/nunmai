from io import BytesIO
import tarfile
import zipfile

import pytest

from nunmai_adapters.bentoml_package import (
    SERVICE_SOURCE,
    ModelPackagingRuntimeError,
    _archive_files,
    _exact_member,
    _safe_zip_members,
)


def _zip(entries: dict[str, bytes]) -> bytes:
    output = BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    return output.getvalue()


def test_candidate_and_bento_archives_reject_unsafe_or_ambiguous_members() -> None:
    assert _safe_zip_members(_zip({"predictor/model.txt": b"model"})) == [
        "predictor/model.txt"
    ]
    with pytest.raises(ModelPackagingRuntimeError, match="bundle_unsafe"):
        _safe_zip_members(_zip({"../model.txt": b"model"}))

    files = _archive_files(
        _zip(
            {
                "src/service.py": SERVICE_SOURCE,
                "src/signature.json": b"{}",
                "env/python/requirements.txt": b"bentoml==1.4.39\n",
            }
        )
    )
    assert _exact_member(files, "service.py") == SERVICE_SOURCE
    with pytest.raises(ModelPackagingRuntimeError, match="required_artifact_missing"):
        _exact_member(
            {
                "one/signature.json": b"{}",
                "two/signature.json": b"{}",
            },
            "signature.json",
        )


def test_native_tar_bento_is_inspected_without_extracting_to_disk() -> None:
    output = BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        payload = b"bentoml==1.4.39\n"
        info = tarfile.TarInfo("env/python/requirements.txt")
        info.size = len(payload)
        archive.addfile(info, BytesIO(payload))

    assert _archive_files(output.getvalue()) == {
        "env/python/requirements.txt": b"bentoml==1.4.39\n"
    }


def test_generated_service_uses_pinned_engines_and_exact_signature_boundary() -> None:
    assert b'bentoml==1.4.39' in SERVICE_SOURCE
    assert b'autogluon.tabular[catboost,lightgbm,xgboost]==1.6.1' in SERVICE_SOURCE
    assert b'set(row) != expected' in SERVICE_SOURCE
    assert b'unsafe model archive' in SERVICE_SOURCE
    assert b'positive_probability' in SERVICE_SOURCE
