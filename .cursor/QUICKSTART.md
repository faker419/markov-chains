# Quick Start Guide

## PostgreSQL Setup

The application requires PostgreSQL authentication. Even though `psql` works without a password (using peer authentication), `psycopg2` requires a password.

### Option 1: Set Password for Your User (Recommended)

Run the setup script:
```bash
./setup_postgres_auth.sh
```

This will prompt you to set a password for your PostgreSQL user.

### Option 2: Use Environment Variable

```bash
export PGPASSWORD=your_password
source venv/bin/activate
python main.py --init-db
```

### Option 3: Use Connection String with Password

```bash
source venv/bin/activate
python main.py --database-url postgresql://issa:your_password@localhost/markov_chains --init-db
```

### Option 4: Create .pgpass File

```bash
echo 'localhost:5432:markov_chains:issa:your_password' >> ~/.pgpass
chmod 600 ~/.pgpass
source venv/bin/activate
python main.py --init-db
```

## Complete Setup Steps

1. **Create virtual environment and install dependencies:**
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Create PostgreSQL database:**
   ```bash
   createdb markov_chains
   ```

3. **Set up authentication** (choose one option above)

4. **Initialize database schema:**
   ```bash
   python main.py --init-db
   ```

5. **Create sample data (optional):**
   ```bash
   python main.py --create-sample-data
   ```

6. **Run simulation:**
   ```bash
   python main.py --alpha 0.5 --demand 10000 --runs 1000
   ```

## Troubleshooting

### "no password supplied" error

This means PostgreSQL authentication is not configured. Use one of the options above to set up authentication.

### "database does not exist" error

Create the database:
```bash
createdb markov_chains
```

### "connection refused" error

Make sure PostgreSQL is running:
```bash
sudo service postgresql start
# or
pg_isready -h localhost
```

