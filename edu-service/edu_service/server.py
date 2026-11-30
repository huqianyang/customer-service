import uvicorn

from edu_service.common.config import get_settings


def main() -> None:
    settings = get_settings()
    uvicorn.run("edu_service.main:app", host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    main()
