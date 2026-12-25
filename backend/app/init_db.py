from app.core.testing_database import create_test_engine
from app.core.database import create_database_schema
import app.models


def main() -> None:
    engine = create_test_engine()
    try:
        create_database_schema(engine)
    finally:
        engine.dispose()
    print("Database tables created.")


if __name__ == "__main__":
    main()
