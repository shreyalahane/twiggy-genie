
import json
import getpass
import os
from pathlib import Path

import mysql.connector


# Project paths
PROJECT_DIR = Path(__file__).resolve().parent.parent
DATASET_DIR = PROJECT_DIR / "dataset" / "extracted" / "twiggy_genie_v1"


def load_json(filename):
    """Read a JSON file and return its contents."""
    file_path = DATASET_DIR / filename

    with open(file_path, "r", encoding="utf-8") as file:
        return json.load(file)


def main():
    print("Loading dataset...")

    restaurants = load_json("restaurants.json")
    dishes = load_json("dishes.json")

    print(f"Restaurants loaded: {len(restaurants)}")
    print(f"Dishes loaded: {len(dishes)}")

    host = os.getenv("DB_HOST", "localhost")
    port = int(os.getenv("DB_PORT", "3306"))
    user = os.getenv("DB_USER", "root")
    database = os.getenv("DB_NAME", "twiggy_genie")
    password = os.getenv("DB_PASSWORD") or getpass.getpass(
        "Enter MySQL password: "
    )

    connection = None

    try:
        connection = mysql.connector.connect(
            host=host,
            port=port,
            user=user,
            password=password
        )

        cursor = connection.cursor()
        cursor.execute(f"CREATE DATABASE IF NOT EXISTS `{database}`")
        cursor.execute(f"USE `{database}`")

        schema_path = PROJECT_DIR / "scripts" / "schema.sql"
        if schema_path.exists():
            schema_sql = schema_path.read_text(encoding="utf-8")
            schema_sql = "\n".join(
                line for line in schema_sql.splitlines()
                if not line.strip().startswith("--")
            )
            for statement in schema_sql.split(";"):
                if statement.strip():
                    cursor.execute(statement)

        # 1. Insert restaurants
        print("\nImporting restaurants...")

        restaurant_sql = """
            INSERT INTO restaurants (
                id, name, city, cuisine, description,
                latitude, longitude, rating, open_hours,
                is_open, price_band
            )
            VALUES (
                %s, %s, %s, %s, %s, %s,
                %s, %s, %s, %s, %s
            )
            ON DUPLICATE KEY UPDATE
                name = VALUES(name),
                city = VALUES(city),
                cuisine = VALUES(cuisine),
                description = VALUES(description),
                latitude = VALUES(latitude),
                longitude = VALUES(longitude),
                rating = VALUES(rating),
                open_hours = VALUES(open_hours),
                is_open = VALUES(is_open),
                price_band = VALUES(price_band)
        """

        restaurant_values = [
            (
                r["id"],
                r["name"],
                r["city"],
                r["cuisine"],
                r["description"],
                r["lat"],
                r["lng"],
                r["rating"],
                r["open_hours"],
                r["is_open"],
                r["price_band"]
            )
            for r in restaurants
        ]

        cursor.executemany(restaurant_sql, restaurant_values)

        print("Restaurants imported successfully.")

        # 2. Insert dishes
        print("\nImporting dishes...")

        dish_sql = """
            INSERT INTO dishes (
                id, restaurant_id, name, veg_type,
                jain_friendly, spice_level, price,
                prep_minutes, rating
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                restaurant_id = VALUES(restaurant_id),
                name = VALUES(name),
                veg_type = VALUES(veg_type),
                jain_friendly = VALUES(jain_friendly),
                spice_level = VALUES(spice_level),
                price = VALUES(price),
                prep_minutes = VALUES(prep_minutes),
                rating = VALUES(rating)
        """

        dish_values = [
            (
                d["id"],
                d["restaurant_id"],
                d["name"],
                d["veg_type"],
                d["jain_friendly"],
                d["spice_level"],
                d["price"],
                d["prep_minutes"],
                d["rating"]
            )
            for d in dishes
        ]

        cursor.executemany(dish_sql, dish_values)

        print("Dishes imported successfully.")

        # 3. Extract unique allergens
        print("\nProcessing allergens...")

        unique_allergens = sorted({
            allergen
            for dish in dishes
            for allergen in dish.get("allergens", [])
        })

        allergen_sql = """
            INSERT IGNORE INTO allergens (allergen_name)
            VALUES (%s)
        """

        cursor.executemany(
            allergen_sql,
            [(allergen,) for allergen in unique_allergens]
        )

        # 4. Get allergen names and their database IDs
        cursor.execute(
            "SELECT id, allergen_name FROM allergens"
        )

        allergen_map = {
            name: allergen_id
            for allergen_id, name in cursor.fetchall()
        }

        # 5. Create dish-allergen relationships
        print("\nCreating dish-allergen relationships...")

        relationship_values = [
            (dish["id"], allergen_map[allergen])
            for dish in dishes
            for allergen in dish.get("allergens", [])
        ]

        # Remove old relationships so a repeat import
        # exactly reflects the current dataset.
        cursor.execute("DELETE FROM dish_allergens")

        if relationship_values:
            relationship_sql = """
                INSERT INTO dish_allergens (dish_id, allergen_id)
                VALUES (%s, %s)
            """

            cursor.executemany(
                relationship_sql,
                relationship_values
            )

        # 6. Verify imported record counts
        cursor.execute("SELECT COUNT(*) FROM restaurants")
        restaurant_count = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM dishes")
        dish_count = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM allergens")
        allergen_count = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM dish_allergens")
        relationship_count = cursor.fetchone()[0]

        connection.commit()

        print("\n========== IMPORT SUMMARY ==========")
        print(f"Restaurants: {restaurant_count}")
        print(f"Dishes: {dish_count}")
        print(f"Unique allergens: {allergen_count}")
        print(f"Dish-allergen relationships: {relationship_count}")
        print("\nDataset import completed successfully!")

    except Exception as error:
        if connection and connection.is_connected():
            connection.rollback()

        print("\nIMPORT FAILED!")
        print("Error:", error)

    finally:
        if connection and connection.is_connected():
            cursor.close()
            connection.close()


if __name__ == "__main__":
    main()
