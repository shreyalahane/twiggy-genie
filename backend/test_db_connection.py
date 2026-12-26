
from sqlalchemy import text

from app.database.connection import engine


try:
    with engine.connect() as connection:
        result = connection.execute(
            text("SELECT DATABASE()")
        )

        database_name = result.scalar()

        print("Database connection successful!")
        print("Connected database:", database_name)

        result = connection.execute(
            text("SELECT COUNT(*) FROM restaurants")
        )

        restaurant_count = result.scalar()

        print("Restaurants available:", restaurant_count)

except Exception as error:
    print("Database connection failed!")
    print("Error:", error)

finally:
    engine.dispose()
