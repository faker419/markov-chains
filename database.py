"""
Database connection and initialization utilities.
"""
import sys
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker, Session
from models import (
    Base, Machine, Mould, DowntimeEvent, SimulationConfig, MachineType,
    MachineMould, Component, ComponentMould, ComponentProcess, MouldInventory, ProcessType
)


def _get_password_from_env_or_pgpass(host, port, database, user):
    """Try to get password from PGPASSWORD env var or .pgpass file."""
    import os
    
    # Try environment variable first
    password = os.getenv('PGPASSWORD')
    if password:
        return password
    
    # Try .pgpass file
    pgpass_path = os.path.expanduser('~/.pgpass')
    if os.path.exists(pgpass_path):
        try:
            with open(pgpass_path, 'r') as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith('#'):
                        continue
                    parts = line.split(':')
                    if len(parts) >= 5:
                        file_host, file_port, file_db, file_user, file_pass = parts[:5]
                        if (file_host == '*' or file_host == host) and \
                           (file_port == '*' or file_port == str(port)) and \
                           (file_db == '*' or file_db == database) and \
                           (file_user == '*' or file_user == user):
                            return file_pass
        except Exception:
            pass
    
    return None


def create_database_engine(database_url: str = None):
    """
    Create database engine.
    
    Args:
        database_url: PostgreSQL connection string. 
                     Default: Uses current system user, tries to get password from env/.pgpass
                     Can also use: postgresql://user@localhost/markov_chains
                     Or: postgresql://user:password@localhost/markov_chains
    
    Returns:
        Engine instance
    """
    import os
    from urllib.parse import urlparse, urlunparse
    
    # Get current user for defaults
    current_user = os.getenv('USER', os.getenv('USERNAME', 'postgres'))
    
    if database_url is None:
        # Build connection string with current user
        database_url = f"postgresql://{current_user}@localhost/markov_chains"
    
    # Parse URL to check if password is missing
    parsed = urlparse(database_url)
    if not parsed.password:
        # Try to get password from environment or .pgpass
        host = parsed.hostname or 'localhost'
        port = parsed.port or 5432
        database = parsed.path.lstrip('/') or 'markov_chains'
        user = parsed.username or current_user
        
        password = _get_password_from_env_or_pgpass(host, port, database, user)
        if password:
            # Reconstruct URL with password
            netloc = f"{user}:{password}@{host}"
            if port != 5432:
                netloc += f":{port}"
            database_url = urlunparse((
                parsed.scheme, netloc, parsed.path,
                parsed.params, parsed.query, parsed.fragment
            ))
    
    try:
        engine = create_engine(database_url, echo=False, connect_args={
            'connect_timeout': 5
        })
        # Test connection
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return engine
    except OperationalError as e:
        error_msg = str(e)
        if "password" in error_msg.lower() or "authentication" in error_msg.lower():
            print("Authentication failed. Please:")
            print("1. Set PGPASSWORD environment variable, OR")
            print("2. Create ~/.pgpass file with format: host:port:database:user:password")
            print("3. Or include password in database_url")
        raise


def ensure_database_exists(database_url: str):
    """Ensure PostgreSQL database exists, create if it doesn't."""
    from urllib.parse import urlparse
    import psycopg2
    from psycopg2.extensions import ISOLATION_LEVEL_AUTOCOMMIT
    
    parsed = urlparse(database_url)
    db_name = parsed.path.lstrip('/') or 'markov_chains'
    
    # Connect to postgres database to create our database
    admin_url = database_url.rsplit('/', 1)[0] + '/postgres'
    try:
        admin_conn = psycopg2.connect(admin_url)
        admin_conn.set_isolation_level(ISOLATION_LEVEL_AUTOCOMMIT)
        cursor = admin_conn.cursor()
        
        # Check if database exists
        cursor.execute(f"SELECT 1 FROM pg_database WHERE datname = '{db_name}'")
        exists = cursor.fetchone()
        
        if not exists:
            cursor.execute(f'CREATE DATABASE {db_name}')
            print(f"Database '{db_name}' created.")
        else:
            print(f"Database '{db_name}' already exists.")
        
        cursor.close()
        admin_conn.close()
    except Exception as e:
        print(f"Note: Could not auto-create database: {e}")
        print(f"Please create database '{db_name}' manually if it doesn't exist.")


def migrate_schema(engine, reset=False):
    """
    Comprehensive migration: updates everything at once.
    
    Args:
        engine: SQLAlchemy engine
        reset: If True, drop all tables and recreate (loses all data)
    """
    from sqlalchemy import inspect, text
    
    if reset:
        print("Resetting database schema (dropping all tables)...")
        # First, manually drop old tables that are no longer in models (BOM, Product)
        # These might have foreign key constraints that prevent normal drop
        with engine.connect() as conn:
            try:
                # Drop old BOM table if it exists (it has foreign keys that block other drops)
                conn.execute(text("DROP TABLE IF EXISTS bom CASCADE"))
                conn.commit()
                print("✓ Dropped old BOM table")
            except Exception as e:
                print(f"  Note: Could not drop BOM table: {e}")
            
            try:
                # Drop old Products table if it exists
                conn.execute(text("DROP TABLE IF EXISTS products CASCADE"))
                conn.commit()
                print("✓ Dropped old Products table")
            except Exception as e:
                print(f"  Note: Could not drop Products table: {e}")
            try:
                conn.execute(text("DROP TABLE IF EXISTS production_history CASCADE"))
                conn.commit()
                print("✓ Dropped old production_history table")
            except Exception as e:
                print(f"  Note: Could not drop production_history table: {e}")
        
        # Now drop all remaining tables
        Base.metadata.drop_all(engine)
        Base.metadata.create_all(engine)
        print("✓ Database schema reset and recreated successfully.")
        return
    
    inspector = inspect(engine)
    existing_tables = inspector.get_table_names()
    
    if not existing_tables:
        # No tables - create fresh
        Base.metadata.create_all(engine)
        print("✓ Database schema created successfully.")
        return
    
    print("Running comprehensive migration...")
    
    with engine.connect() as conn:
        # STEP 1: Migrate enum values FIRST (before any queries)
        if 'machines' in existing_tables:
            try:
                # Try multiple SQL approaches for enum migration
                sql_attempts = [
                    "UPDATE machines SET machine_type = 'injector' WHERE machine_type::text IN ('preform_injector', 'direct_injector')",
                    "UPDATE machines SET machine_type = 'injector'::machinetype WHERE machine_type::text = 'preform_injector' OR machine_type::text = 'direct_injector'"
                ]
                for sql in sql_attempts:
                    try:
                        result = conn.execute(text(sql))
                        if result.rowcount > 0:
                            print(f"✓ Migrated {result.rowcount} machine(s) enum values to INJECTOR")
                            break
                    except:
                        continue
                conn.commit()
            except Exception as e:
                print(f"  Note: Enum migration: {e}")
        
        # STEP 2: Add all missing columns to all tables in one pass
        table_migrations = {
            'machines': [
                ('electronic_wait_minutes', 'FLOAT DEFAULT 0.0'),
                ('requires_heating', 'BOOLEAN DEFAULT FALSE'),
                ('preheat_target_temp', 'FLOAT DEFAULT 0.0'),
                ('heat_rate', 'FLOAT DEFAULT 0.0'),
                ('decay_rate', 'FLOAT DEFAULT 0.0'),
                ('cycle_time_seconds', 'FLOAT'),
                ('updated_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
            ],
            'moulds': [
                ('runner_type', 'VARCHAR'),  # 'hot_runner' or 'cold_runner' or NULL
                ('is_hot_runner', 'BOOLEAN DEFAULT FALSE'),  # For simulation: changeover duration logic
                ('mould_group', 'VARCHAR'),  # Group name for mould sets (e.g. "Spout Red Cover")
                ('copy_number', 'INTEGER'),  # Copy number within set (1, 2, 3, etc.)
                ('updated_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
            ],
            'bom': [
                ('sequence_order', 'INTEGER DEFAULT 1'),
                ('updated_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
            ],
            'components': [
                ('is_intermediate', 'BOOLEAN DEFAULT FALSE'),
                ('initial_stock', 'FLOAT DEFAULT 0.0'),
                ('updated_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
            ],
            'products': [
                ('updated_at', 'TIMESTAMP DEFAULT CURRENT_TIMESTAMP')
            ],
            'components': [
                ('demand', 'FLOAT DEFAULT 0.0')
            ],
            'simulation_results': [
                ('material_starvation_minutes', 'FLOAT DEFAULT 0.0')
            ]
        }
        
        for table_name, columns in table_migrations.items():
            if table_name not in existing_tables:
                continue
            
            existing_columns = [col['name'] for col in inspector.get_columns(table_name)]
            
            for col_name, col_def in columns:
                if col_name not in existing_columns:
                    try:
                        conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_def}"))
                        print(f"✓ Added {table_name}.{col_name}")
                    except Exception as e:
                        print(f"  Note: Could not add {table_name}.{col_name}: {e}")
            
            # Remove obsolete tonnage and thermal columns if they exist
            if table_name == 'machines':
                obsolete_cols = ['tonnage', 'thermal_recovery_rate', 'thermal_decay_rate']
                for col in obsolete_cols:
                    if col in existing_columns:
                        try:
                            conn.execute(text(f"ALTER TABLE machines DROP COLUMN {col}"))
                            print(f"✓ Removed {table_name}.{col}")
                        except Exception as e:
                            print(f"  Note: Could not remove {table_name}.{col}: {e}")
            
            if table_name == 'moulds':
                obsolete_cols = ['tonnage_required', 'is_running_preform', 'description']
                for col in obsolete_cols:
                    if col in existing_columns:
                        try:
                            conn.execute(text(f"ALTER TABLE moulds DROP COLUMN {col}"))
                            print(f"✓ Removed {table_name}.{col}")
                        except Exception as e:
                            print(f"  Note: Could not remove {table_name}.{col}: {e}")
            
            if table_name == 'components' and 'description' in existing_columns:
                try:
                    conn.execute(text("ALTER TABLE components DROP COLUMN description"))
                    print("✓ Removed components.description")
                except Exception as e:
                    print(f"  Note: Could not remove components.description: {e}")
            
            # Remove obsolete columns
            if table_name == 'moulds' and 'machine_id' in existing_columns:
                try:
                    conn.execute(text("ALTER TABLE moulds DROP CONSTRAINT IF EXISTS moulds_machine_id_fkey"))
                    conn.execute(text("ALTER TABLE moulds DROP COLUMN machine_id"))
                    print(f"✓ Removed {table_name}.machine_id")
                except Exception as e:
                    print(f"  Note: Could not remove {table_name}.machine_id: {e}")
            
            # Migrate machines: remove max_capacity_per_hour, ensure cycle_time_seconds exists
            if table_name == 'machines':
                existing_columns = [col['name'] for col in inspector.get_columns('machines')]
                
                # Add cycle_time_seconds if missing (calculate from max_capacity if it exists)
                if 'cycle_time_seconds' not in existing_columns:
                    if 'max_capacity_per_hour' in existing_columns:
                        # Try to estimate cycle_time from max_capacity (assume 48 cavities as default)
                        # This is a rough estimate - user should update manually
                        try:
                            conn.execute(text("""
                                ALTER TABLE machines 
                                ADD COLUMN cycle_time_seconds FLOAT DEFAULT 18.0
                            """))
                            print("✓ Added machines.cycle_time_seconds (default 18.0)")
                        except Exception as e:
                            print(f"  Note: Could not add cycle_time_seconds: {e}")
                    else:
                        # No max_capacity, just add cycle_time_seconds
                        try:
                            conn.execute(text("""
                                ALTER TABLE machines 
                                ADD COLUMN cycle_time_seconds FLOAT DEFAULT 18.0
                            """))
                            print("✓ Added machines.cycle_time_seconds (default 18.0)")
                        except Exception as e:
                            print(f"  Note: Could not add cycle_time_seconds: {e}")
                
                # Update any NULL cycle_time_seconds to default 18.0
                try:
                    result = conn.execute(text("""
                        UPDATE machines 
                        SET cycle_time_seconds = 18.0 
                        WHERE cycle_time_seconds IS NULL
                    """))
                    conn.commit()
                    if result.rowcount > 0:
                        print(f"✓ Updated {result.rowcount} machines with NULL cycle_time_seconds to 18.0")
                except Exception as e:
                    print(f"  Note: Could not update NULL cycle_time_seconds: {e}")
                
                # Remove max_capacity_per_hour if it exists
                if 'max_capacity_per_hour' in existing_columns:
                    try:
                        conn.execute(text("ALTER TABLE machines DROP COLUMN max_capacity_per_hour"))
                        print("✓ Removed machines.max_capacity_per_hour")
                    except Exception as e:
                        print(f"  Note: Could not remove max_capacity_per_hour: {e}")
                
                # Remove has_ups column if it exists (replaced by electronic_wait_minutes = 0)
                if 'has_ups' in existing_columns:
                    try:
                        conn.execute(text("ALTER TABLE machines DROP COLUMN has_ups"))
                        print("✓ Removed machines.has_ups (replaced by electronic_wait_minutes = 0)")
                    except Exception as e:
                        print(f"  Note: Could not remove has_ups: {e}")
                        print(f"  Note: Could not remove max_capacity_per_hour: {e}")
        
        conn.commit()
    
    # STEP 3: Create any new tables that don't exist
    Base.metadata.create_all(engine)
    print("✓ Comprehensive migration completed.")


def migrate_enum_values(engine):
    """
    Quick enum migration (called before queries to prevent LookupError).
    
    Args:
        engine: SQLAlchemy engine
    """
    from sqlalchemy import inspect, text
    
    inspector = inspect(engine)
    
    if 'machines' not in inspector.get_table_names():
        return
    
    with engine.connect() as conn:
        try:
            sql_attempts = [
                "UPDATE machines SET machine_type = 'injector' WHERE machine_type::text IN ('preform_injector', 'direct_injector')",
                "UPDATE machines SET machine_type = 'injector'::machinetype WHERE machine_type::text = 'preform_injector' OR machine_type::text = 'direct_injector'"
            ]
            for sql in sql_attempts:
                try:
                    result = conn.execute(text(sql))
                    conn.commit()
                    if result.rowcount > 0:
                        return  # Success
                except:
                    continue
        except:
            pass


def init_database(engine, database_url: str = None, reset=False):
    """
    Initialize database schema.
    
    Args:
        engine: SQLAlchemy engine
        database_url: Database URL (for auto-creating PostgreSQL database)
        reset: If True, drop all tables and recreate (loses all data). 
               If False, migrate existing schema comprehensively.
    """
    # Ensure PostgreSQL database exists
    if database_url:
        ensure_database_exists(database_url)
    
    try:
        migrate_schema(engine, reset=reset)
    except Exception as e:
        print(f"Error initializing database schema: {e}")
        raise


def get_session(engine) -> Session:
    """
    Get database session.
    
    Args:
        engine: SQLAlchemy engine
    
    Returns:
        Session instance
    """
    SessionLocal = sessionmaker(bind=engine)
    return SessionLocal()


def create_initial_data(session: Session, mermaid_file: str = 'production_flow.txt'):
    """
    Create initial factory data from Mermaid graph (actual factory data).
    
    This uses the seed_from_mermaid.py logic to populate the database with
    real factory machines, moulds, and relationships from production_flow.txt.
    
    Args:
        session: SQLAlchemy session
        mermaid_file: Path to Mermaid graph file (default: production_flow.txt)
    """
    import os
    from seed_from_mermaid import seed_database
    
    # Check if data already exists
    if session.query(Machine).count() > 0:
        print("Initial data already exists. Skipping creation.")
        return
    
    # Check if mermaid file exists
    if not os.path.exists(mermaid_file):
        print(f"Warning: Mermaid file '{mermaid_file}' not found. Using default sample data instead.")
        _create_fallback_sample_data(session)
        return
    
    # Use the seed script to populate from actual factory data
    try:
        seed_database(session, mermaid_file)
        # Verify data was created
        machine_count = session.query(Machine).count()
        mould_count = session.query(Mould).count()
        if machine_count == 0 or mould_count == 0:
            raise Exception(f"Seed completed but no data found. Machines: {machine_count}, Moulds: {mould_count}")
        print(f"Initial factory data created successfully: {machine_count} machines, {mould_count} moulds")
    except Exception as e:
        import traceback
        error_msg = f"Error seeding from Mermaid graph: {e}\n{traceback.format_exc()}"
        print(error_msg)
        raise Exception(error_msg)  # Re-raise so Streamlit can show it


def _create_fallback_sample_data(session: Session):
    """
    Create minimal fallback sample data if Mermaid file is not available.
    This should rarely be used - prefer create_initial_data with Mermaid file.
    """
    from datetime import datetime, timedelta
    import random
    import json
    
    # Create minimal test data
    preform_component = Component(
        name="Preform",
        initial_stock=10000.0,
        is_intermediate=True,
        demand=0.0
    )
    bottle_component = Component(
        name="Bottle",
        initial_stock=0.0,
        is_intermediate=False,
        demand=3650000.0
    )
    session.add_all([preform_component, bottle_component])
    session.flush()
    
    # Create minimal machines
    preform_injector = Machine(
        name="IM1",
        machine_type=MachineType.INJECTOR,
        cycle_time_seconds=18.0,
        electronic_wait_minutes=40.0,
        preheat_target_temp=220.0,
        heat_rate=0.917,
        decay_rate=0.10
    )
    session.add(preform_injector)
    session.flush()
    
    session.commit()
    print("Fallback sample data created (minimal).")


# Keep create_sample_data as alias for backward compatibility
def create_sample_data(session: Session):
    """Alias for create_initial_data (backward compatibility)."""
    create_initial_data(session)
