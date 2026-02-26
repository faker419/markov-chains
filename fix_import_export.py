#!/usr/bin/env python3
"""
Iterative fix script for import/export round-trip.
Resets DB, imports, exports, compares, and reports issues.
"""
import sys
import os
from database import create_database_engine, get_session, init_database
from seed_from_mermaid import seed_database
from export_mermaid import export_to_mermaid

def main():
    database_url = "postgresql://localhost/markov_chains"
    mermaid_file = "production_flow.txt"
    output_file = "test_export.mmd"
    
    print("=" * 60)
    print("ITERATIVE IMPORT/EXPORT FIX")
    print("=" * 60)
    
    # Step 1: Reset database
    print("\n[1/4] Resetting database...")
    engine = create_database_engine(database_url)
    try:
        init_database(engine, database_url, reset=True)
        print("   ✓ Database reset complete")
    except Exception as e:
        print(f"   ✗ Error: {e}")
        return 1
    
    # Step 2: Import from Mermaid
    print(f"\n[2/4] Importing from {mermaid_file}...")
    session = get_session(engine)
    try:
        seed_database(session, mermaid_file)
        print("   ✓ Import complete")
    except Exception as e:
        print(f"   ✗ Error: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        session.close()
    
    # Step 3: Export to Mermaid
    print(f"\n[3/4] Exporting to {output_file}...")
    session = get_session(engine)
    try:
        mermaid_content = export_to_mermaid(session)
        with open(output_file, 'w') as f:
            f.write(mermaid_content)
        print(f"   ✓ Export complete")
    except Exception as e:
        print(f"   ✗ Error: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        session.close()
    
    # Step 4: Report
    print(f"\n[4/4] Export saved to {output_file}")
    print("\nNext steps:")
    print("  1. Compare test_export.mmd with production_flow.txt")
    print("  2. Fix discrepancies in seed_from_mermaid.py or export_mermaid.py")
    print("  3. Run this script again")
    
    return 0

if __name__ == '__main__':
    sys.exit(main())







