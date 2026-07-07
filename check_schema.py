import inspect
from sqlalchemy import create_engine, MetaData
from db.session import Base
from db.config import settings

# Load models to populate Base.metadata
import models.task
import models.worker
import models.activity_log
import models.task_dependency

engine = create_engine(settings.database_url)
metadata = MetaData()
metadata.reflect(bind=engine)

print("--- DB Tables ---")
for table in metadata.tables.values():
    print(f"Table: {table.name}")
    for column in table.columns:
        print(f"  - {column.name}: {column.type}")

print("\n--- Model Tables ---")
for table in Base.metadata.tables.values():
    print(f"Table: {table.name}")
    for column in table.columns:
        print(f"  - {column.name}: {column.type}")

