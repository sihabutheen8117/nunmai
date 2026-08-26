"""BentoML packaging boundary for accepted immutable model candidates."""

from dataclasses import dataclass
import hashlib
from importlib import metadata
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import tarfile
import tempfile
from typing import Protocol, runtime_checkable
import zipfile

import numpy as np

from nunmai_adapters import inference_transformer as transformer_runtime
from nunmai_adapters.inference_transformer import transform_rows


class ModelPackagingRuntimeError(RuntimeError):
    """Safe, machine-readable failure at the packaging worker boundary."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class PackageBuildResult:
    packager_version: str
    bento_tag: str
    service_source_sha256: str
    preprocessor_source_sha256: str
    dependency_lock_sha256: str
    package_bundle: bytes
    image_reference: str
    image_digest: str
    source_probabilities: np.ndarray
    packaged_probabilities: np.ndarray
    packaged_features: np.ndarray
    packaged_model_sha256: str
    packaged_signature_sha256: str
    packaged_transformer_sha256: str


@runtime_checkable
class ModelPackager(Protocol):
    packager_name: str

    def build_and_verify(
        self,
        *,
        deployment_id: str,
        model_version_id: str,
        selected_model_name: str,
        selected_threshold: float,
        feature_names: list[str],
        model_bundle: bytes,
        signature_json: bytes,
        transformer_json: bytes,
        parity_raw_rows: list[dict[str, object]],
        parity_features: np.ndarray,
    ) -> PackageBuildResult: ...


PREPROCESSOR_SOURCE = Path(transformer_runtime.__file__).read_bytes()


SERVICE_SOURCE = b'''from pathlib import Path
from tempfile import TemporaryDirectory
import json
import zipfile

import bentoml
import numpy as np
import pandas as pd
from autogluon.tabular import TabularPredictor
from inference_transformer import transform_rows, transformer_input_columns


image = (
    bentoml.images.Image(python_version="3.13")
    .python_packages(
        "bentoml==1.4.39",
        "autogluon.tabular[catboost,lightgbm,xgboost]==1.6.1",
    )
)


@bentoml.service(name="nunmai_model", image=image, path_prefix="/v1")
class NunmaiModelService:
    def __init__(self) -> None:
        root = Path(__file__).resolve().parent
        self.signature = json.loads((root / "signature.json").read_text("utf-8"))
        self.transformer = json.loads((root / "transformer.json").read_text("utf-8"))
        self.input_names = transformer_input_columns(self.transformer)
        self.feature_names = [item["name"] for item in self.signature["inputs"]]
        self.threshold = float(self.signature["selected_threshold"])
        self._temporary = TemporaryDirectory(prefix="nunmai-serving-model-")
        with zipfile.ZipFile(root / "candidate-model.zip") as archive:
            for member in archive.infolist():
                path = Path(member.filename)
                if path.is_absolute() or ".." in path.parts:
                    raise RuntimeError("unsafe model archive")
            archive.extractall(self._temporary.name)
        self.predictor = TabularPredictor.load(self._temporary.name)

    @bentoml.api(route="/predict")
    def predict(self, rows: list[dict[str, object]]) -> list[dict[str, float | bool]]:
        expected = set(self.input_names)
        if not rows or any(set(row) != expected for row in rows):
            raise ValueError("inputs must exactly match the serving signature")
        features = transform_rows(self.transformer, rows, self.feature_names)
        frame = pd.DataFrame(features, columns=self.feature_names, dtype=np.float64)
        values = self.predictor.predict_proba(frame, as_multiclass=True)
        selected = 1 if 1 in values.columns else values.columns[-1]
        probabilities = np.asarray(values[selected], dtype=np.float64)
        return [
            {
                "positive_probability": float(probability),
                "predicted_positive": bool(probability >= self.threshold),
            }
            for probability in probabilities
        ]
'''


def _bytes_file(content: bytes):
    from io import BytesIO

    return BytesIO(content)


def _safe_zip_members(content: bytes) -> list[str]:
    try:
        with zipfile.ZipFile(_bytes_file(content)) as archive:
            names = [item.filename for item in archive.infolist() if not item.is_dir()]
    except (OSError, zipfile.BadZipFile) as exc:
        raise ModelPackagingRuntimeError("candidate_model_bundle_invalid") from exc
    if not names:
        raise ModelPackagingRuntimeError("candidate_model_bundle_empty")
    for name in names:
        path = PurePosixPath(name.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts:
            raise ModelPackagingRuntimeError("candidate_model_bundle_unsafe")
    return names


def _extract_zip(content: bytes, root: Path) -> None:
    _safe_zip_members(content)
    with zipfile.ZipFile(_bytes_file(content)) as archive:
        archive.extractall(root)


def _predict_bundle(
    model_bundle: bytes,
    feature_names: list[str],
    selected_model_name: str,
    features: np.ndarray,
) -> np.ndarray:
    try:
        import pandas as pd
        from autogluon.tabular import TabularPredictor
    except ImportError as exc:
        raise ModelPackagingRuntimeError("autogluon_serving_runtime_unavailable") from exc
    with tempfile.TemporaryDirectory(prefix="nunmai-package-parity-") as directory:
        root = Path(directory)
        _extract_zip(model_bundle, root)
        try:
            predictor = TabularPredictor.load(str(root))
            probabilities = predictor.predict_proba(
                pd.DataFrame(features, columns=feature_names),
                model=selected_model_name,
                as_multiclass=True,
            )
            columns = probabilities.columns
            selected = 1 if 1 in columns else columns[-1]
            values = np.asarray(probabilities[selected], dtype=np.float64).reshape(-1)
        except Exception as exc:
            raise ModelPackagingRuntimeError("autogluon_package_prediction_failed") from exc
    if (
        values.shape != (len(features),)
        or not np.all(np.isfinite(values))
        or np.any(values < 0)
        or np.any(values > 1)
    ):
        raise ModelPackagingRuntimeError("autogluon_package_probabilities_invalid")
    return values


def _archive_files(content: bytes) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    try:
        with zipfile.ZipFile(_bytes_file(content)) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                name = member.filename.replace("\\", "/")
                path = PurePosixPath(name)
                if path.is_absolute() or ".." in path.parts:
                    raise ModelPackagingRuntimeError("bento_archive_unsafe")
                files[name] = archive.read(member)
            return files
    except zipfile.BadZipFile:
        pass
    try:
        with tarfile.open(fileobj=_bytes_file(content), mode="r:*") as archive:
            for member in archive.getmembers():
                if not member.isfile():
                    continue
                path = PurePosixPath(member.name.replace("\\", "/"))
                if path.is_absolute() or ".." in path.parts:
                    raise ModelPackagingRuntimeError("bento_archive_unsafe")
                stream = archive.extractfile(member)
                if stream is None:
                    raise ModelPackagingRuntimeError("bento_archive_invalid")
                files[str(path)] = stream.read()
    except (OSError, tarfile.TarError) as exc:
        raise ModelPackagingRuntimeError("bento_archive_invalid") from exc
    if not files:
        raise ModelPackagingRuntimeError("bento_archive_empty")
    return files


def _exact_member(files: dict[str, bytes], filename: str) -> bytes:
    matches = [
        content
        for name, content in files.items()
        if name.endswith(f"/{filename}") or name == filename
    ]
    if len(matches) != 1:
        raise ModelPackagingRuntimeError("bento_required_artifact_missing")
    return matches[0]


class BentoMLCliPackager(ModelPackager):
    """Build and containerize one Bento in an isolated packaging worker."""

    packager_name = "bentoml"
    supported_version = "1.4.39"

    @staticmethod
    def _runtime() -> tuple[str, str]:
        executable = shutil.which("bentoml")
        try:
            version = metadata.version("bentoml")
        except metadata.PackageNotFoundError as exc:
            raise ModelPackagingRuntimeError("bentoml_runtime_unavailable") from exc
        if executable is None:
            raise ModelPackagingRuntimeError("bentoml_cli_unavailable")
        if version != BentoMLCliPackager.supported_version:
            raise ModelPackagingRuntimeError("bentoml_version_mismatch")
        return executable, version

    @staticmethod
    def _run(args: list[str], *, cwd: Path, environment: dict[str, str]) -> str:
        try:
            completed = subprocess.run(
                args,
                cwd=cwd,
                env=environment,
                check=True,
                capture_output=True,
                text=True,
                timeout=1800,
            )
        except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
            raise ModelPackagingRuntimeError("bentoml_build_failed") from exc
        return completed.stdout.strip()

    def build_and_verify(
        self,
        *,
        deployment_id: str,
        model_version_id: str,
        selected_model_name: str,
        selected_threshold: float,
        feature_names: list[str],
        model_bundle: bytes,
        signature_json: bytes,
        transformer_json: bytes,
        parity_raw_rows: list[dict[str, object]],
        parity_features: np.ndarray,
    ) -> PackageBuildResult:
        del selected_threshold
        if (
            parity_features.ndim != 2
            or parity_features.shape[1] != len(feature_names)
            or not np.all(np.isfinite(parity_features))
        ):
            raise ModelPackagingRuntimeError("package_parity_features_invalid")
        _safe_zip_members(model_bundle)
        try:
            json.loads(signature_json)
            json.loads(transformer_json)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ModelPackagingRuntimeError("package_json_evidence_invalid") from exc
        executable, version = self._runtime()
        service_name = f"nunmai_{deployment_id.removeprefix('dep_').replace('-', '')}"
        bento_version = model_version_id.removeprefix("mdl_").replace("-", "")
        expected_tag = f"{service_name}:{bento_version}"
        image_tag = f"nunmai/{service_name}:{bento_version}"
        source_probabilities = _predict_bundle(
            model_bundle,
            feature_names,
            selected_model_name,
            parity_features,
        )
        with tempfile.TemporaryDirectory(prefix="nunmai-bentoml-package-") as directory:
            root = Path(directory)
            context = root / "context"
            context.mkdir()
            (context / "service.py").write_bytes(SERVICE_SOURCE)
            (context / "candidate-model.zip").write_bytes(model_bundle)
            (context / "signature.json").write_bytes(signature_json)
            (context / "transformer.json").write_bytes(transformer_json)
            (context / "inference_transformer.py").write_bytes(PREPROCESSOR_SOURCE)
            (context / "bentofile.yaml").write_text(
                "\n".join(
                    [
                        'service: "service:NunmaiModelService"',
                        "include:",
                        '  - "service.py"',
                        '  - "candidate-model.zip"',
                        '  - "signature.json"',
                        '  - "transformer.json"',
                        '  - "inference_transformer.py"',
                        "python:",
                        "  packages:",
                        f'    - "bentoml=={version}"',
                        '    - "autogluon.tabular[catboost,lightgbm,xgboost]==1.6.1"',
                        "  lock_packages: true",
                        "docker:",
                        '  python_version: "3.13"',
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            environment = os.environ.copy()
            environment["BENTOML_HOME"] = str(root / "bentoml-home")
            environment["BENTOML_DO_NOT_TRACK"] = "true"
            tag = self._run(
                [
                    executable,
                    "build",
                    str(context),
                    "--name",
                    service_name,
                    "--version",
                    bento_version,
                    "--output",
                    "tag",
                    "--do-not-track",
                ],
                cwd=context,
                environment=environment,
            ).splitlines()[-1]
            if tag != expected_tag:
                raise ModelPackagingRuntimeError("bentoml_tag_mismatch")
            bundle_path = root / "model.bento"
            self._run(
                [executable, "export", tag, str(bundle_path), "--do-not-track"],
                cwd=context,
                environment=environment,
            )
            iid_path = root / "image-id.txt"
            self._run(
                [
                    executable,
                    "containerize",
                    tag,
                    "--image-tag",
                    image_tag,
                    "--platform",
                    "linux/amd64",
                    "--iidfile",
                    str(iid_path),
                    "--do-not-track",
                ],
                cwd=context,
                environment=environment,
            )
            try:
                package_bundle = bundle_path.read_bytes()
                image_digest = iid_path.read_text("utf-8").strip()
            except OSError as exc:
                raise ModelPackagingRuntimeError("bentoml_build_evidence_missing") from exc
        if (
            not package_bundle
            or not image_digest.startswith("sha256:")
            or len(image_digest) != 71
        ):
            raise ModelPackagingRuntimeError("bentoml_build_evidence_invalid")
        files = _archive_files(package_bundle)
        packaged_model = _exact_member(files, "candidate-model.zip")
        packaged_signature = _exact_member(files, "signature.json")
        packaged_transformer = _exact_member(files, "transformer.json")
        packaged_service = _exact_member(files, "service.py")
        packaged_preprocessor = _exact_member(files, "inference_transformer.py")
        if packaged_preprocessor != PREPROCESSOR_SOURCE:
            raise ModelPackagingRuntimeError("bentoml_preprocessor_source_mismatch")
        lock_candidates = [
            content
            for name, content in sorted(files.items())
            if "requirements" in name.lower()
            and (name.endswith(".txt") or name.endswith(".lock"))
        ]
        if not lock_candidates:
            raise ModelPackagingRuntimeError("bentoml_dependency_lock_missing")
        dependency_lock = b"\n".join(lock_candidates)
        try:
            packaged_transformer_payload = json.loads(packaged_transformer)
            packaged_features = transform_rows(
                packaged_transformer_payload,
                parity_raw_rows,
                feature_names,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise ModelPackagingRuntimeError("bentoml_preprocessing_failed") from exc
        packaged_probabilities = _predict_bundle(
            packaged_model,
            feature_names,
            selected_model_name,
            packaged_features,
        )
        return PackageBuildResult(
            packager_version=version,
            bento_tag=tag,
            service_source_sha256=hashlib.sha256(packaged_service).hexdigest(),
            preprocessor_source_sha256=hashlib.sha256(
                packaged_preprocessor
            ).hexdigest(),
            dependency_lock_sha256=hashlib.sha256(dependency_lock).hexdigest(),
            package_bundle=package_bundle,
            image_reference=f"{image_tag}@{image_digest}",
            image_digest=image_digest,
            source_probabilities=source_probabilities,
            packaged_probabilities=packaged_probabilities,
            packaged_features=packaged_features,
            packaged_model_sha256=hashlib.sha256(packaged_model).hexdigest(),
            packaged_signature_sha256=hashlib.sha256(packaged_signature).hexdigest(),
            packaged_transformer_sha256=hashlib.sha256(packaged_transformer).hexdigest(),
        )
