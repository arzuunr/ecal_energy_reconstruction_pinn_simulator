"""
Integration tests for CMS Particle Detector Visualization
Tests API endpoints, event structure, and physics constraints
"""
import json
import requests
import sqlite3
from pathlib import Path

BASE_URL = "http://localhost:5001"

def test_api_events_list():
    """Test GET /api/events returns valid event list"""
    response = requests.get(f"{BASE_URL}/api/events")
    assert response.status_code == 200, f"Expected 200, got {response.status_code}"
    
    data = response.json()
    assert data['success'] == True
    assert data['count'] == 70
    assert len(data['events']) == 70
    
    for event in data['events']:
        assert 'event_id' in event
        assert 'collision_energy' in event
        assert 'particle_count' in event
        assert 'timestamp' in event
    
    print("✓ /api/events - list endpoint")

def test_api_single_event():
    """Test GET /api/events/<id> returns complete event"""
    response = requests.get(f"{BASE_URL}/api/events/0")
    assert response.status_code == 200
    
    data = response.json()
    assert data['success'] == True
    
    event = data['data']
    assert 'event_id' in event
    assert 'collision_energy' in event
    assert 'particles' in event
    assert 'ecal_clusters' in event
    assert 'hcal_clusters' in event
    assert 'timestamp' in event
    
    # Verify particle schema
    for particle in event['particles']:
        assert all(k in particle for k in ['id', 'type', 'pt', 'eta', 'phi', 'charge', 'energy'])
        assert particle['type'] in ['electron', 'muon', 'photon', 'pion', 'kaon', 'proton', 'neutron']
        assert -2.5 <= particle['eta'] <= 2.5
        assert particle['pt'] > 0
    
    # Verify ECAL cluster schema
    for cluster in event['ecal_clusters']:
        assert all(k in cluster for k in ['energy', 'eta', 'phi', 'x', 'y', 'z'])
        assert cluster['energy'] >= 0
    
    print("✓ /api/events/<id> - single event endpoint")

def test_api_geometry():
    """Test GET /api/detector/geometry returns geometry data"""
    response = requests.get(f"{BASE_URL}/api/detector/geometry")
    assert response.status_code == 200
    
    data = response.json()
    assert data['success'] == True
    assert 'subdetectors' in data
    
    subdetectors = data['subdetectors']
    assert len(subdetectors) == 4  # ECAL, HCAL, Tracker, Muon
    
    subdetector_names = {s['subdetector_name'] for s in subdetectors}
    assert subdetector_names == {'ECAL', 'HCAL', 'Tracker', 'Muon'}
    
    for sub in subdetectors:
        assert 'color_hex' in sub
        assert 'radius_cm' in sub
        assert 'description' in sub
        assert sub['color_hex'].startswith('#')
    
    print("✓ /api/detector/geometry - geometry endpoint")

def test_api_statistics():
    """Test GET /api/statistics/<id> returns event statistics"""
    response = requests.get(f"{BASE_URL}/api/statistics/0")
    assert response.status_code == 200
    
    data = response.json()
    assert data['success'] == True
    
    stats = data['data']
    assert 'event_id' in stats
    assert 'particle_count' in stats
    assert 'energy_sum' in stats
    assert 'invariant_masses' in stats
    assert 'pt_distribution' in stats
    
    # Verify pt_distribution has bins and counts
    # Note: bins has length n_bins+1 (boundaries), counts has length n_bins
    pt_dist = stats['pt_distribution']
    assert 'bins' in pt_dist
    assert 'counts' in pt_dist
    assert len(pt_dist['bins']) == len(pt_dist['counts']) + 1, \
        f"Expected bins length = counts + 1, got {len(pt_dist['bins'])} vs {len(pt_dist['counts'])}"
    
    print("✓ /api/statistics/<id> - statistics endpoint")

def test_database_schema():
    """Test database has correct schema"""
    db_path = Path("events.db")
    assert db_path.exists(), "events.db not found"
    
    conn = sqlite3.connect(str(db_path))
    cursor = conn.cursor()
    
    # Check tables exist
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = {row[0] for row in cursor.fetchall()}
    
    assert 'events' in tables
    assert 'statistics' in tables
    assert 'detector_geometry' in tables
    
    # Check events table columns
    cursor.execute("PRAGMA table_info(events)")
    event_cols = {row[1] for row in cursor.fetchall()}
    required_cols = {'event_id', 'collision_energy', 'particles', 'ecal_clusters', 'hcal_clusters', 'timestamp'}
    assert required_cols.issubset(event_cols)
    
    # Check we have 70 events
    cursor.execute("SELECT COUNT(*) FROM events")
    event_count = cursor.fetchone()[0]
    assert event_count == 70, f"Expected 70 events, got {event_count}"
    
    conn.close()
    print("✓ Database schema validation")

def test_physics_constraints():
    """Test physics constraints in events"""
    response = requests.get(f"{BASE_URL}/api/events/0")
    event = response.json()['data']
    
    # Check energy conservation is roughly maintained
    total_particle_energy = sum(p.get('energy', 0) for p in event['particles'])
    
    # At least some particles should have energy
    assert total_particle_energy > 0, "Particles should have non-zero energy"
    
    # Check pseudorapidity coverage
    for particle in event['particles']:
        assert -2.5 <= particle['eta'] <= 2.5, f"Eta out of range: {particle['eta']}"
        assert 0 <= particle['phi'] <= 2 * 3.14159, f"Phi out of range: {particle['phi']}"
    
    # Check collision energy is correct
    assert event['collision_energy'] == 8000.0, "Collision energy should be 8 TeV"
    
    print("✓ Physics constraints validation")

def test_event_consistency():
    """Test consistency across multiple events"""
    response = requests.get(f"{BASE_URL}/api/events")
    events_summary = response.json()['events']
    
    # Check all events have same collision energy
    energies = {e['collision_energy'] for e in events_summary}
    assert len(energies) == 1, "All events should have same collision energy"
    assert list(energies)[0] == 8000.0
    
    # Check particle counts are reasonable (2-15 particles per event)
    particle_counts = [e['particle_count'] for e in events_summary]
    assert all(2 <= count <= 15 for count in particle_counts), \
        f"Particle counts should be 2-15, got {set(particle_counts)}"
    
    print("✓ Event consistency validation")

def run_all_tests():
    """Run all tests"""
    print("\n" + "="*60)
    print("CMS DETECTOR VISUALIZATION - API & DATA VALIDATION")
    print("="*60 + "\n")
    
    try:
        test_api_events_list()
        test_api_single_event()
        test_api_geometry()
        test_api_statistics()
        test_database_schema()
        test_physics_constraints()
        test_event_consistency()
        
        print("\n" + "="*60)
        print("✅ ALL TESTS PASSED")
        print("="*60 + "\n")
        return True
        
    except AssertionError as e:
        print(f"\n❌ TEST FAILED: {e}")
        return False
    except requests.exceptions.ConnectionError:
        print("\n❌ Cannot connect to Flask server at http://localhost:5001")
        print("   Please ensure 'python app.py' is running")
        return False
    except Exception as e:
        print(f"\n❌ UNEXPECTED ERROR: {e}")
        return False

if __name__ == "__main__":
    import sys
    success = run_all_tests()
    sys.exit(0 if success else 1)
