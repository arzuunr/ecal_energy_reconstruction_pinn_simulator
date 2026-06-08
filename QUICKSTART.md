# 🚀 QUICK START GUIDE

Get CMS Particle Detector Visualization running in 2 minutes.

## Step 1: Install Dependencies (1 minute)

```bash
cd /Users/arzu/Downloads/ecal_energy_reconstruction
pip3 install -r requirements.txt
```

## Step 2: Start Server (30 seconds)

```bash
python3 app.py
```

You'll see:
```
✓ Database initialized: events.db
✓ Detector geometry initialized
Generating 70 collision events...
  Generated 10/70 events
  Generated 20/70 events
  ...
  Generated 70/70 events
✓ Generated 70 events in database
Starting server on 0.0.0.0:5001
 * Running on http://127.0.0.1:5001
```

## Step 3: Open in Browser (instant)

**Visit**: http://localhost:5001

---

## 🎮 USING THE APP

### Left Side - 3D Visualization
- **Mouse Drag**: Rotate detector
- **Scroll**: Zoom in/out
- **Double-Click**: Reset view
- **Buttons**: Side View, End-Cap View, Top View presets

### Bottom - Playback Controls
- **◀ Previous**: Go to previous event
- **▶ Play**: Auto-advance through events
- **Next ▶**: Go to next event
- **Slider**: Jump to any event (0-69)

### Right Side - Analytics
- Shows 5 real-time charts:
  1. Particle multiplicity
  2. pT distribution
  3. Invariant mass
  4. ECAL energy sum
  5. Detector occupancy

### Top - Event Info
- Event ID
- Collision energy (8.0 TeV)
- Number of particles
- Event timestamp

---

## ⌨️ KEYBOARD SHORTCUTS

| Key | Action |
|-----|--------|
| **←** | Previous event |
| **→** | Next event |
| **Space** | Play/Pause |
| **R** | Reset camera |

---

## 🧪 VERIFY EVERYTHING WORKS

Run tests in another terminal:

```bash
python3 test.py
```

Expected output:
```
============================================================
CMS DETECTOR VISUALIZATION - API & DATA VALIDATION
============================================================

✓ /api/events - list endpoint
✓ /api/events/<id> - single event endpoint
✓ /api/detector/geometry - geometry endpoint
✓ /api/statistics/<id> - statistics endpoint
✓ Database schema validation
✓ Physics constraints validation
✓ Event consistency validation

============================================================
✅ ALL TESTS PASSED
============================================================
```

---

## 📊 WHAT YOU'RE SEEING

### 3D Visualization Components

**Particle Tracks** (colored lines from center):
- 🔴 Red = Electrons
- 🔵 Blue = Muons  
- 🟡 Yellow = Photons
- 🟢 Green = Hadrons (pions, kaons)

**Energy Deposits** (spheres with gradient colors):
- 🔵 Blue = Low energy
- 🟣 Purple = Medium energy
- 🔴 Red = High energy
- Size ∝ √(energy)

**Detector Geometry**:
- Transparent cylinder = CMS barrel
- Grid reference = Coordinate system

### Analytics Charts

**Particle Multiplicity**: How many of each particle type  
**pT Distribution**: Transverse momentum spectrum  
**Invariant Mass**: All possible 2-body combinations  
**ECAL Energy**: Total electromagnetic calorimeter energy  
**Detector Occupancy**: How many particles in each detector

---

## 🛑 STOP SERVER

Press **Ctrl+C** in the terminal

```
KeyboardInterrupt
Shutting down...
```

---

## ❓ TROUBLESHOOTING

### "Port 5001 in use"
```bash
# Kill process on port 5001
lsof -ti:5001 | xargs kill -9
```

### "ModuleNotFoundError: No module named 'flask'"
```bash
pip3 install -r requirements.txt
```

### "Cannot connect to localhost:5001"
- Make sure `python3 app.py` is running
- Check there are no errors in the terminal
- Try http://localhost:5001 (not 0.0.0.0)

### 3D geometry not loading
- Check browser console (F12)
- Verify cms_160518_01.gltf and .bin exist
- Try refreshing page

---

## 📚 LEARN MORE

- **Full README**: See `README.md`
- **API Documentation**: See `README.md` (API Endpoints section)
- **Deployment Guide**: See `DEPLOYMENT.md`
- **Project Status**: See `STATUS.md`
- **Project Summary**: See `SUMMARY.md`

---

## 🎯 NEXT STEPS

### Try Different Events
Use the slider (bottom right) to jump between 70 different collision events.

### Explore the 3D View
- Rotate to see detector from different angles
- Use preset buttons for standard views
- Zoom in to examine individual particles

### Analyze the Data
- Watch how particle types change between events
- Compare pT distributions
- Track energy distributions across detectors

### Deploy to Cloud
See `DEPLOYMENT.md` for AWS, Docker, Heroku, Google Cloud options.

---

## 💡 PHYSICS FACTS

- **Collision Energy**: 8 TeV (CMS Run-2 at Large Hadron Collider)
- **Detector**: CMS (Compact Muon Solenoid)
- **Pseudorapidity**: -2.5 to 2.5 (barrel coverage)
- **Particle Types**: Electrons, muons, photons, hadrons
- **ECAL**: Electromagnetic calorimeter (Lead Tungstate crystals)
- **HCAL**: Hadron calorimeter (brass + plastic scintillator)

---

## ✅ YOU'RE DONE!

You now have a fully functional CMS particle detector visualization running locally!

**Questions?** Check the README.md or DEPLOYMENT.md files.

**Ready for production?** See DEPLOYMENT.md for cloud deployment options.

---

Happy exploring! 🎉
