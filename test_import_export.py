#!/usr/bin/env python3
"""
Test script to verify import/export round-trip.
Resets DB, imports from production_flow.txt, exports, and compares.
"""
import sys
from database import create_database_engine, get_session, init_database
from seed_from_mermaid import seed_database
from export_mermaid import export_to_mermaid
import difflib

def normalize_mermaid(content):
    """Normalize Mermaid content for comparison (remove whitespace differences, etc.)"""
    lines = []
    for line in content.split('\n'):
        line = line.strip()
        if line and not line.startswith('//'):
            lines.append(line)
    return '\n'.join(lines)

def compare_files(original_path, generated_path):
    """Compare two Mermaid files and return differences."""
    with open(original_path, 'r') as f:
        original = f.read()
    
    with open(generated_path, 'r') as f:
        generated = f.read()
    
    # Normalize both
    original_norm = normalize_mermaid(original)
    generated_norm = normalize_mermaid(generated)
    
    # Split into lines for diff
    original_lines = original_norm.split('\n')
    generated_lines = generated_norm.split('\n')
    
    diff = list(difflib.unified_diff(
        original_lines,
        generated_lines,
        fromfile='original (production_flow.txt)',
        tofile='generated (export)',
        lineterm=''
    ))
    
    return diff, original_norm == generated_norm

def main():
    database_url = "postgresql://localhost/markov_chains"
    mermaid_file = "production_flow.txt"
    output_file = "test_export.mmd"
    
    print("=" * 60)
    print("IMPORT/EXPORT ROUND-TRIP TEST")
    print("=" * 60)
    
    # Step 1: Reset database
    print("\n1. Resetting database...")
    engine = create_database_engine(database_url)
    try:
        init_database(engine, database_url, reset=True)
        print("   ✓ Database reset complete")
    except Exception as e:
        print(f"   ✗ Error resetting database: {e}")
        return 1
    
    # Step 2: Import from Mermaid
    print(f"\n2. Importing from {mermaid_file}...")
    session = get_session(engine)
    try:
        seed_database(session, mermaid_file)
        print("   ✓ Import complete")
    except Exception as e:
        print(f"   ✗ Error importing: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        session.close()
    
    # Step 3: Export to Mermaid
    print(f"\n3. Exporting to {output_file}...")
    session = get_session(engine)
    try:
        mermaid_content = export_to_mermaid(session)
        with open(output_file, 'w') as f:
            f.write(mermaid_content)
        print(f"   ✓ Export complete ({len(mermaid_content)} characters)")
    except Exception as e:
        print(f"   ✗ Error exporting: {e}")
        import traceback
        traceback.print_exc()
        return 1
    finally:
        session.close()
    
    # Step 4: Compare
    print(f"\n4. Comparing {mermaid_file} with {output_file}...")
    diff, is_match = compare_files(mermaid_file, output_file)
    
    if is_match:
        print("   ✓ Files match perfectly!")
        return 0
    else:
        print(f"   ✗ Files differ ({len(diff)} diff lines)")
        print("\nDifferences:")
        print("-" * 60)
        for line in diff[:100]:  # Show first 100 lines of diff
            print(line)
        if len(diff) > 100:
            print(f"\n... and {len(diff) - 100} more lines")
        print("-" * 60)
        return 1

if __name__ == '__main__':
    sys.exit(main())







