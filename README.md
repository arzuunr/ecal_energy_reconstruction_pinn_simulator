# CMS Particle Detector - Interactive Event Visualization

A real-time 3D interactive visualization of particle collision events from the CMS (Compact Muon Solenoid) detector at CERN. Built with Three.js, Flask, and Chart.js.

## 🎯 Features

### 3D Visualization
- **CMS Detector Geometry**: Interactive 3D model of the detector with barrel and endcap visualization
- **Particle Tracks**: Straight-line tracks from the collision vertex colored by particle type
  - Red: Electrons/positrons
  - Blue: Muons
  - Yellow: Photons
  - Green: Hadrons (pions, kaons)
- **Energy Deposits**: ECAL clusters rendered as spheres with size and color representing energy (Viridis colormap)
- **Camera Controls**: 
  - Mouse drag to rotate
  - Scroll wheel to zoom
  - Double-click to reset view
  - Preset views: Side View, End-Cap View, Top View

### Analytics Dashboard
- **Particle Multiplicity Histogram**: Count of particles by type
- **pT Distribution**: Transverse momentum spectrum
- **Invariant Mass Distribution**: 2-body invariant masses from all particle pairs
- **ECAL Energy Sum**: Total energy deposited in calorimeter
- **Detector Occupancy**: Particle distribution across subdetectors

### Event Navigation
- **Play/Pause Autoplay**: Automatically cycle through events
- **Previous/Next Buttons**: Manual event navigation
- **Event Slider**: Jump to any event
- **Event Info Panel**: Displays event ID, collision energy, timestamp, particle count

## 🚀 Quick Start

### Requirements
- Python 3.9+
- Modern web browser (Chrome, Firefox, Safari, Edge)

### Installation

```bash
# Clone or download the project
cd ecal_energy_reconstruction

# Install dependencies
pip install -r requirements.txt

# Run the server
python app.py
```

The server will start on `http://localhost:5001`

**Note**: On first run, the server generates 70 collision events (~5 seconds). Subsequent runs load from the cache.

## 📡 API Endpoints

All endpoints return JSON responses.

### GET /api/events
Get summary of all pre-generated events.

**Response**:
```json
{
  "success": true,
  "count": 70,
  "events": [
    {
      "event_id": 0,
      "collision_energy": 8000.0,
      "particle_count": 5,
      "timestamp": "2026-05-27T15:32:46Z"
    },
    ...
  ]
}
```

### GET /api/events/<event_id>
Get full event data including particles and energy clusters.

**Response**:
```json
{
  "success": true,
  "data": {
    "event_id": 0,
    "collision_energy": 8000.0,
    "timestamp": "2026-05-27T15:32:46Z",
    "particles": [
      {
        "id": 0,
        "type": "electron",
        "pt": 45.2,
        "eta": -1.5,
        "phi": 2.1,
        "charge": -1,
        "energy": 125.4
      },
      ...
    ],
    "ecal_clusters": [
      {
        "energy": 120.5,
        "eta": -0.5,
        "phi": 1.2,
        "x": 150,
        "y": 200,
        "z": 300
      },
      ...
    ],
    "hcal_clusters": [...]
  }
}
```

### GET /api/detector/geometry
Get CMS subdetector metadata and color scheme.

**Response**:
```json
{
  "success": true,
  "subdetectors": [
    {
      "subdetector_name": "ECAL",
      "color_hex": "#e74c3c",
      "radius_cm": 130.0,
      "description": "Electromagnetic Calorimeter"
    },
    ...
  ]
}
```

### GET /api/statistics/<event_id>
Get pre-computed statistics for an event.

**Response**:
```json
{
  "success": true,
  "data": {
    "event_id": 0,
    "particle_count": 5,
    "energy_sum": 450.2,
    "pt_distribution": {
      "bins": [...],
      "counts": [...]
    },
    "invariant_masses": [120.5, 91.2, ...]
  }
}
```

### GET /api/detector/geometry
Get detector geometry file (GLTF model).

## 🎮 Keyboard Shortcuts

| Key | Action |
|-----|--------|
| **Arrow Left** | Previous event |
| **Arrow Right** | Next event |
| **Space** | Play/Pause autoplay |
| **R** | Reset camera view |
| **1** | Side view |
| **2** | End-cap view |
| **3** | Top view |

## 📊 Physics Details

### Event Generation
- **Collision Energy**: 8 TeV (CMS Run-2)
- **Particle Multiplicity**: 2-15 particles per event
- **pT Spectrum**: Exponential distribution (realistic for hadron collisions)
- **Pseudorapidity Range**: -2.5 to 2.5 (barrel coverage)

### Particle Types
- **Electrons** / **Positrons**: Leave clean EM showers in ECAL
- **Muons**: Penetrate all calorimeters, detected in muon chambers
- **Photons**: EM shower in ECAL (no track in tracker)
- **Hadrons** (pions, kaons, protons): Create hadronic showers in HCAL

### Energy Deposits
- ECAL clusters extracted from the shower grid with energy threshold at 1% of max
- Cluster positions converted to detector coordinates
- Size and color represent deposited energy (Viridis colormap: blue=low, red=high)

## 🗄️ Data Storage

Events are cached in SQLite database (`events.db`) with three tables:

1. **events**: Full event data (particles, clusters, metadata)
2. **statistics**: Pre-computed histograms and distributions
3. **detector_geometry**: Subdetector configuration

To regenerate events, delete `events.db` and restart the server.

## 🐳 Docker Deployment

Build and run the visualization in a Docker container:

```bash
docker build -t cms-visualization .
docker run -p 5001:5001 cms-visualization
```

Access at `http://localhost:5001`

## 📁 Project Structure

```
.
├── app.py                           # Flask backend + event generation
├── config.py                        # Configuration constants
├── database.py                      # SQLite database layer
├── ecal_simulator_complete.py       # Physics simulation engine
├── requirements.txt                 # Python dependencies
├── templates/
│   └── index.html                   # Main web app
├── static/
│   └── css/
│       └── style.css                # Styling (optional)
├── cms_160518_01.gltf              # CMS 3D geometry model
├── cms_160518_01.bin               # GLTF binary data
├── Dockerfile                       # Container configuration
└── README.md                        # This file
```

## 🔧 Configuration

Edit `config.py` to customize:

```python
EVENTS_COUNT = 70              # Number of events to generate
COLLISION_ENERGY_GEV = 8000    # Collision energy
API_PORT = 5001                # Flask server port
HISTOGRAM_BINS = 50            # Chart histogram resolution
```

## 🧪 Testing

Run unit tests:

```bash
python test.py
```

Tests verify:
- Event JSON schema
- Geometry loading
- API endpoint responses
- Physics constraints (energy conservation, shower profiles)

## 🎨 Customization

### Color Scheme
Edit particle colors in `config.py`:
```python
PARTICLE_COLORS = {
    "electron": "#ff0000",
    "muon": "#0000ff",
    ...
}
```

### Performance
- Reduce `HISTOGRAM_BINS` for faster chart rendering
- Limit ECAL clusters with threshold adjustment in `generate_ecal_clusters()`
- Use `API_DEBUG = False` in production

## 🤝 Physics References

- CMS Collaboration (2021): "Electron and photon reconstruction and identification with the CMS experiment at the CERN LHC" - JINST 16, P05014
- CMS ECAL Technical Design Report - CERN-LHCC-97-033
- GEANT4 Physics Guide v10.7

## 📝 License

Open source - educational use

## 🙋 Support

For issues or questions:
1. Check the browser console for JavaScript errors
2. Check Flask server logs for API errors
3. Verify port 5001 is not in use: `lsof -i :5001`
4. Ensure all dependencies installed: `pip install -r requirements.txt`

---

**Version**: 1.0.0  
**Last Updated**: May 2026  
**Tested on**: macOS 12+, Python 3.9+, Chrome 120+, Firefox 120+
