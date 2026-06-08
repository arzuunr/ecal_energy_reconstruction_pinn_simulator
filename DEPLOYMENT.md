# CMS Particle Detector Visualization - Deployment Guide

## 🚀 LOCAL DEVELOPMENT

### Quick Start (macOS/Linux)

```bash
# 1. Clone/download project
cd ecal_energy_reconstruction

# 2. Install dependencies
pip3 install -r requirements.txt

# 3. Run server
python3 app.py

# 4. Open browser
# http://localhost:5001
```

The server will:
1. Initialize SQLite database
2. Generate 70 collision events (~5 seconds)
3. Start Flask on port 5001

### System Requirements
- Python 3.9 or higher
- ~50 MB disk space for database + geometry files
- Modern web browser (Chrome 90+, Firefox 88+, Safari 14+)

---

## 🐳 DOCKER DEPLOYMENT

### Build Image

```bash
docker build -t cms-visualization:latest .
```

### Run Container

```bash
# Basic usage
docker run -p 5001:5001 cms-visualization

# With volume mount (persistent data)
docker run -p 5001:5001 \
  -v /path/to/data:/app/data \
  cms-visualization

# Background daemon
docker run -d -p 5001:5001 \
  --name cms-viz \
  cms-visualization
```

### Push to Registry

```bash
# Docker Hub
docker tag cms-visualization:latest username/cms-visualization:latest
docker push username/cms-visualization:latest

# AWS ECR
aws ecr get-login-password | docker login --username AWS --password-stdin 123456789.dkr.ecr.us-east-1.amazonaws.com
docker tag cms-visualization:latest 123456789.dkr.ecr.us-east-1.amazonaws.com/cms-visualization:latest
docker push 123456789.dkr.ecr.us-east-1.amazonaws.com/cms-visualization:latest
```

---

## ☁️ CLOUD DEPLOYMENT

### AWS EC2

```bash
# 1. Launch EC2 instance (Python 3.9, 2GB+ RAM)
# 2. SSH into instance
ssh ec2-user@your-instance-ip

# 3. Install dependencies
sudo yum install python39 pip
pip3 install -r requirements.txt

# 4. Run with gunicorn (production)
pip3 install gunicorn
gunicorn -w 4 -b 0.0.0.0:5001 app:app

# 5. (Optional) Set up Nginx reverse proxy
# See nginx.conf example below
```

### Heroku

```bash
# 1. Install Heroku CLI
# 2. Create Procfile
echo "web: gunicorn app:app" > Procfile

# 3. Deploy
heroku login
heroku create cms-visualization
git push heroku main
heroku open
```

### Google Cloud Run

```bash
# 1. Create Dockerfile (already provided)
# 2. Build and push
gcloud builds submit --tag gcr.io/PROJECT_ID/cms-visualization

# 3. Deploy
gcloud run deploy cms-visualization \
  --image gcr.io/PROJECT_ID/cms-visualization \
  --platform managed \
  --port 5001
```

---

## 🔒 PRODUCTION SETUP

### Nginx Reverse Proxy

Create `nginx.conf`:

```nginx
upstream cms_app {
    server 127.0.0.1:5001;
}

server {
    listen 80;
    server_name cms-detector.example.com;
    
    # Redirect HTTP to HTTPS
    return 301 https://$server_name$request_uri;
}

server {
    listen 443 ssl http2;
    server_name cms-detector.example.com;
    
    ssl_certificate /etc/letsencrypt/live/cms-detector.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/cms-detector.example.com/privkey.pem;
    
    client_max_body_size 100M;
    
    location / {
        proxy_pass http://cms_app;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
    
    location /static/ {
        alias /app/static/;
        expires 7d;
    }
}
```

### Gunicorn Worker Configuration

Create `wsgi.py`:

```python
import app as application

if __name__ == "__main__":
    application.app.run()
```

Run with:

```bash
gunicorn --workers 4 \
         --worker-class sync \
         --bind 127.0.0.1:5001 \
         --timeout 60 \
         --access-logfile access.log \
         --error-logfile error.log \
         wsgi:application
```

### SSL/TLS Certificates

Use Let's Encrypt:

```bash
sudo apt install certbot python3-certbot-nginx
sudo certbot certonly --nginx -d cms-detector.example.com
```

---

## 📊 MONITORING & LOGGING

### Application Logs

```bash
# See Flask logs
tail -f /var/log/cms-visualization/app.log

# Set log level
export FLASK_ENV=production
export FLASK_LOG_LEVEL=INFO
```

### Performance Metrics

Monitor with:
- **New Relic**: `pip install newrelic` + configuration
- **Prometheus**: Export metrics from Flask
- **Datadog**: Agent-based monitoring

### Database Maintenance

```bash
# Backup database
cp events.db events.db.backup

# Vacuum database (optimize)
sqlite3 events.db "VACUUM;"

# Check integrity
sqlite3 events.db "PRAGMA integrity_check;"

# Regenerate events (delete old database)
rm events.db
# Restart server to regenerate
```

---

## 🧪 HEALTH CHECKS

### Endpoint Monitoring

```bash
# Check if server is running
curl -s http://localhost:5001/api/events > /dev/null && echo "OK" || echo "DOWN"

# Get event count
curl -s http://localhost:5001/api/events | jq '.count'

# Check response time
time curl -s http://localhost:5001/api/events > /dev/null
```

### Automated Health Check Script

Create `healthcheck.sh`:

```bash
#!/bin/bash
URL="http://localhost:5001/api/events"
RESPONSE=$(curl -s -o /dev/null -w "%{http_code}" $URL)

if [ $RESPONSE -eq 200 ]; then
    echo "OK"
    exit 0
else
    echo "FAILED - HTTP $RESPONSE"
    exit 1
fi
```

---

## 🔧 CONFIGURATION FOR PRODUCTION

Edit `config.py` before deployment:

```python
# API settings
API_HOST = "0.0.0.0"
API_PORT = 5001
API_DEBUG = False              # Disable debug mode!

# Production security
FLASK_ENV = "production"
SESSION_COOKIE_SECURE = True
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"

# Performance
MAX_CONTENT_LENGTH = 100 * 1024 * 1024  # 100MB max request
```

---

## 🔐 SECURITY CHECKLIST

- [x] Update `config.py` with `API_DEBUG = False`
- [x] Use HTTPS/TLS certificates
- [x] Set strong SECRET_KEY if using sessions
- [x] Configure CORS headers appropriately
- [x] Implement rate limiting (Flask-Limiter)
- [x] Add authentication if needed (Flask-Login)
- [x] Keep dependencies updated (`pip list --outdated`)
- [x] Run security scan (safety check)

```bash
# Check for security vulnerabilities
pip install safety
safety check
```

---

## 📈 SCALING CONSIDERATIONS

### Horizontal Scaling

For multiple servers:
1. Load balancer (AWS ELB, NGINX)
2. Shared database (PostgreSQL instead of SQLite)
3. Session store (Redis)

Example for PostgreSQL:

```python
# In database.py, replace SQLite with PostgreSQL
import psycopg2
DB_URL = "postgresql://user:password@host/cms_db"
```

### Vertical Scaling

For single server:
- Increase worker count: `gunicorn --workers 8`
- Optimize database queries
- Enable caching (Redis)
- Profile with `cProfile`

---

## 🆘 TROUBLESHOOTING

### Issue: Port already in use
```bash
lsof -ti:5001 | xargs kill -9
```

### Issue: Database locked
```bash
rm events.db events.db-wal events.db-shm
# Restart server
```

### Issue: Out of memory
- Reduce `EVENTS_COUNT` in `config.py`
- Limit ECAL clusters
- Enable swap space

### Issue: Slow response times
```bash
# Profile with Flask-DebugToolbar
pip install flask-debugtoolbar

# Check database indexes
sqlite3 events.db "EXPLAIN QUERY PLAN SELECT * FROM events;"
```

---

## 📋 DEPLOYMENT CHECKLIST

- [ ] Install Python 3.9+
- [ ] Install dependencies: `pip install -r requirements.txt`
- [ ] Update `config.py` for production
- [ ] Set up SSL/TLS certificates
- [ ] Configure reverse proxy (Nginx/Apache)
- [ ] Test locally: `python app.py`
- [ ] Run integration tests: `python test.py`
- [ ] Set up monitoring/logging
- [ ] Configure backup strategy
- [ ] Document runbook for ops team
- [ ] Set up alerting
- [ ] Perform load testing
- [ ] Deploy to production
- [ ] Monitor for first 24 hours

---

## 📞 SUPPORT

- **Documentation**: See README.md
- **API Docs**: Endpoints documented in README.md
- **Issues**: Check troubleshooting section above
- **Physics**: See CMS ECAL Technical Design Report

---

**Last Updated**: May 2026  
**Version**: 1.0.0
