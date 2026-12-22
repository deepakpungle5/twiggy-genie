from app.core.database import create_database_schema
import app.models


def main() -> None:
    create_database_schema()
    print("Database tables created.")


if __name__ == "__main__":
    main()
