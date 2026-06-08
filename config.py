"""
Configuration constants for CMS detector visualization
"""
import os

# Deployment (Vercel / other serverless hosts set VERCEL=1)
IS_VERCEL = os.environ.get("VERCEL") == "1"
IS_SERVERLESS = IS_VERCEL or bool(os.environ.get("AWS_LAMBDA_FUNCTION_NAME"))

# Event generation
EVENTS_COUNT = 300  # Subset served to 3D visualizer (WebGL-safe)
METRICS_DATASET_SIZE = 5000  # Full pool for 80/20 reconstruction metrics
METRICS_TEST_MIN = 1000  # Minimum held-out test events
TRAIN_FRACTION = 0.8
VISUALIZATION_EVENT_COUNT = 300
COLLISION_ENERGY_GEV = 8000  # 8 TeV (CMS Run-2)
EVENTS_SEED = 42  # For reproducibility
METRICS_CACHE_PATH = "static/data/reconstruction_metrics.json"
METRICS_ABLATION_CACHE_PATH = "static/data/metrics_ablation.json"
EVENTS_BOOTSTRAP_PATH = "static/data/viz_events_bootstrap.json"
METRICS_LAMBDA_PHYS = 0.01
PILE_UP_MU = 6.0          # CMS 2011 Run-B average pile-up interactions

# Physics simulation parameters
ENERGY_MIN_GEV = 10.0
ENERGY_MAX_GEV = 500.0
ETA_MIN = -2.5
ETA_MAX = 2.5
PT_MIN_GEV = 0.5
PT_MAX_GEV = 500.0

# Detector geometry
ECAL_RADIUS_CM = 130.0  # Approximate barrel radius
HCAL_RADIUS_CM = 180.0
MUON_RADIUS_CM = 700.0
DETECTOR_LENGTH_CM = 700.0  # Z-extent

# Particle type colors (RGB hex)
PARTICLE_COLORS = {
    "electron": "#ff0000",      # Red
    "positron": "#ff0000",      # Red
    "muon": "#0000ff",          # Blue
    "photon": "#ffff00",        # Yellow
    "pion": "#00ff00",          # Green
    "kaon": "#00ff00",          # Green
    "proton": "#00ff00",        # Green
    "neutron": "#00ff00",       # Green
}

# Subdetector colors
SUBDETECTOR_COLORS = {
    "ECAL": "#e74c3c",   # CERN Red
    "HCAL": "#27ae60",   # CERN Green
    "Tracker": "#3498db",  # CERN Blue
    "Muon": "#f39c12",   # CERN Orange
}

# API settings
API_HOST = "0.0.0.0"
API_PORT = 5001
API_DEBUG = True

# Database (ephemeral on serverless — events loaded from bootstrap JSON)
DATABASE_PATH = "/tmp/events.db" if IS_SERVERLESS else "events.db"

# Frontend
FRONTEND_TITLE = "CMS Particle Detector - Interactive Event Visualization"
FRONTEND_SUBTITLE = "Real Particle Collision Events"

# Analytics
HISTOGRAM_BINS = 50
MAX_2BODY_COMBINATIONS = 500  # Limit invariant mass calculations
