"""Dagster job that executes one already-authorized durable batch attempt."""

import dagster as dg


COMMAND_CONFIG = {
    "schema_version": dg.Field(str),
    "organization_id": dg.Field(str),
    "project_id": dg.Field(str),
    "batch_job_id": dg.Field(str),
    "attempt_id": dg.Field(str),
    "attempt_number": dg.Field(int),
    "correlation_id": dg.Field(str),
}


@dg.op(name="execute_batch_prediction", config_schema=COMMAND_CONFIG)
def execute_batch_prediction(context: dg.OpExecutionContext) -> None:
    # Imports stay inside the op so the Dagster code server can load definitions
    # independently of the heavyweight AutoGluon scoring runtime.
    from nunmai_api.artifact_dependencies import get_artifact_store
    from nunmai_api.batch_execution_service import BatchExecutionCoordinator
    from nunmai_api.batch_prediction_dependencies import get_batch_prediction_runtime
    from nunmai_api.repository import get_repository
    from nunmai_adapters.orchestration import InlineBatchOrchestrator
    from nunmai_contracts.batch_execution import (
        BatchExecutionState,
        BatchOrchestrationCommand,
    )

    command = BatchOrchestrationCommand.model_validate(context.op_config)
    coordinator = BatchExecutionCoordinator(
        get_repository(),
        get_artifact_store(),
        get_batch_prediction_runtime(),
        InlineBatchOrchestrator(),
    )
    job = coordinator.execute_attempt(
        organization_id=command.organization_id,
        project_id=command.project_id,
        batch_job_id=command.batch_job_id,
        attempt_id=command.attempt_id,
    )
    context.add_output_metadata(
        {
            "batch_job_id": command.batch_job_id,
            "attempt_id": command.attempt_id,
            "attempt_number": command.attempt_number,
            "state": job.state.value,
        }
    )
    if job.state != BatchExecutionState.SUCCEEDED:
        failure_code = job.attempts[-1].failure_code or "batch_attempt_not_succeeded"
        raise dg.Failure(
            description=f"Nunmai batch attempt failed with safe code: {failure_code}"
        )


@dg.job(name="nunmai_batch_prediction")
def nunmai_batch_prediction() -> None:
    execute_batch_prediction()


defs = dg.Definitions(jobs=[nunmai_batch_prediction])
