"""Run explicitly against the configured database; delete only this demo's row."""

from ai_platform_api.database import (
    connect_database, create_workload, delete_workload, get_workload,
    list_workloads, update_workload_state,
)
from ai_platform_api.domain import InferenceSpec, Workload, WorkloadState


def main() -> None:
    workload = Workload(spec=InferenceSpec(
        type="inference", name="database-demo", namespace="ml", model="demo-model",
    ))

    with connect_database() as connection:
        create_workload(connection, workload)
        print("Created:", get_workload(connection, workload.id))

        update_workload_state(connection, workload.id, WorkloadState.RUNNING)
        print("Updated:", get_workload(connection, workload.id))
        print("First 20 workloads:", list_workloads(connection))

        delete_workload(connection, workload.id)
        print("After deletion:", get_workload(connection, workload.id))


if __name__ == "__main__":
    main()
