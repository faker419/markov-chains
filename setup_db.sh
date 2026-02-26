#!/bin/bash
# Setup script for PostgreSQL database

set -e

DB_NAME="markov_chains"
DB_USER="${PGUSER:-$USER}"

echo "Setting up PostgreSQL database for Stochastic Capacity Simulator..."
echo ""

# Check if PostgreSQL is running
if ! pg_isready -q; then
    echo "Error: PostgreSQL is not running."
    echo "Start it with: sudo service postgresql start"
    exit 1
fi

# Check if database exists
if psql -lqt | cut -d \| -f 1 | grep -qw "$DB_NAME"; then
    echo "Database '$DB_NAME' already exists."
    read -p "Do you want to drop and recreate it? (y/N): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        echo "Dropping existing database..."
        dropdb "$DB_NAME" || true
    else
        echo "Using existing database."
        exit 0
    fi
fi

# Create database
echo "Creating database '$DB_NAME'..."
createdb "$DB_NAME"

echo ""
echo "Database created successfully!"
echo ""
echo "Next steps:"
echo "1. Initialize schema: python3 main.py --init-db"
echo "2. Create sample data: python3 main.py --create-sample-data"
echo "3. Run simulation: python3 main.py --alpha 0.5 --demand 10000"

