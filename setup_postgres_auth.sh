#!/bin/bash
# Setup PostgreSQL authentication for the markov-chains project

echo "PostgreSQL Authentication Setup"
echo "================================"
echo ""
echo "psycopg2 requires a password, even though psql works without one."
echo ""

read -p "Do you want to set a password for user 'issa'? (y/N): " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    read -sp "Enter password for PostgreSQL user 'issa': " password
    echo
    read -sp "Confirm password: " password2
    echo
    
    if [ "$password" != "$password2" ]; then
        echo "Passwords don't match. Exiting."
        exit 1
    fi
    
    # Set password
    psql -c "ALTER USER issa WITH PASSWORD '$password';" 2>&1
    
    if [ $? -eq 0 ]; then
        echo ""
        echo "✓ Password set successfully!"
        echo ""
        echo "You can now use the connection string:"
        echo "  postgresql://issa:$password@localhost/markov_chains"
        echo ""
        echo "Or set it as an environment variable:"
        echo "  export PGPASSWORD='$password'"
        echo ""
        read -p "Do you want to create a .pgpass file? (y/N): " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            echo "localhost:5432:markov_chains:issa:$password" >> ~/.pgpass
            chmod 600 ~/.pgpass
            echo "✓ Created ~/.pgpass file"
        fi
    else
        echo "Error setting password. You may need to run as postgres user:"
        echo "  sudo -u postgres psql -c \"ALTER USER issa WITH PASSWORD 'your_password';\""
    fi
else
    echo ""
    echo "Alternative options:"
    echo "1. Set PGPASSWORD environment variable:"
    echo "   export PGPASSWORD=your_password"
    echo ""
    echo "2. Use password in connection string:"
    echo "   python main.py --database-url postgresql://issa:password@localhost/markov_chains"
    echo ""
    echo "3. Create ~/.pgpass file manually:"
    echo "   echo 'localhost:5432:markov_chains:issa:your_password' >> ~/.pgpass"
    echo "   chmod 600 ~/.pgpass"
fi

