from app.core.database import get_engine
import app.models


def main() -> None:
    app.models.Base.metadata.create_all(bind=get_engine())
    print("Database tables created.")


if __name__ == "__main__":
    main()
