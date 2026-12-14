"""Retry up to 100 pending workloads once: python -m ai_platform_api.worker."""

from ai_platform_api.service import WorkloadService


def main() -> None:
    service = WorkloadService.from_env()
    try:
        print(f"Processed {service.recover()} pending workload intents")
    finally:
        service.close()


if __name__ == "__main__":
    main()
