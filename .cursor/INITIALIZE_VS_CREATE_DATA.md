# Initialize Schema vs Create Initial Data - Explained

## Two Different Operations

### 🔄 Initialize/Migrate Schema
**What it does:**
- Creates database tables (if they don't exist)
- Updates existing tables with new columns (migration)
- Handles schema changes (adds/removes columns, updates types)
- **Does NOT add any data** - only creates/updates table structure

**When to use:**
- First time setting up the database
- After code changes that modify the database schema
- When you see "Database schema not initialized" warning

**What you'll see after:**
- Empty tables (no machines, no moulds, no data)
- You need to populate data separately

---

### 🌱 Create Initial Data (from Mermaid Graph)
**What it does:**
- Populates the database with actual factory data
- Reads `production_flow.txt` (Mermaid graph)
- Creates machines (IM1, IM10, BM1-BM14, SBM2-SBM6, etc.)
- Creates moulds with proper names
- Creates MachineMould relationships (compatibility)
- Sets correct thermal parameters (IM1/IM10 get 220°C preheat, etc.)

**When to use:**
- After initializing schema (or if schema already exists)
- When you want to populate with factory data from the Mermaid graph
- First time setting up the system

**What you'll see after:**
- Machines populated (IM1, IM10, BM1, etc.)
- Moulds populated (M13_13.5g_Mould, EBM1_125ML_Rambo_Powder, etc.)
- MachineMould relationships created
- Machines visible in "Machines" tab
- Moulds visible in "Moulds" tab

---

## Typical Workflow

1. **First Time Setup:**
   ```
   1. Click "🔄 Initialize/Migrate Schema" → Creates empty tables
   2. Click "🌱 Create Initial Data" → Populates with factory data
   3. Go to Data Management → Verify machines/moulds are there
   4. Update cycle times, cavitation from actual production data
   ```

2. **After Code Changes:**
   ```
   1. Click "🔄 Initialize/Migrate Schema" → Updates table structure
   2. Existing data is preserved (unless you reset)
   ```

3. **Starting Fresh:**
   ```
   1. Click "🗑️ Reset Database" → Deletes everything
   2. Click "🔄 Initialize/Migrate Schema" → Creates tables
   3. Click "🌱 Create Initial Data" → Populates data
   ```

---

## Important Notes

- **Initialize Schema** does NOT require components to exist
- **Create Initial Data** creates machines and moulds, but NOT components
- Components are created separately in the "Components" tab
- Machines and Moulds will show in their respective tabs even if no components exist
- If machines/moulds don't show, check:
  - Did you run "Create Initial Data"?
  - Is `production_flow.txt` in the project root?
  - Check the browser console for errors

---

## UI/UX Fix

Previously, if no components existed, it might have seemed like machines/moulds weren't showing. This has been fixed:
- Machines tab now shows helpful message if no machines exist
- Moulds tab now shows helpful message if no moulds exist
- Components tab shows helpful message if no components exist
- All tabs are always visible and functional

