"""
Database schema and helpers for CMS event storage
"""
import sqlite3
import json
from pathlib import Path
from typing import Dict, List, Optional
import logging

logger = logging.getLogger(__name__)

class EventDatabase:
    def __init__(self, db_path: str = "events.db"):
        self.db_path = db_path
        self.init_schema()
    
    def init_schema(self):
        """Create tables if they don't exist"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Events table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER UNIQUE NOT NULL,
                collision_energy REAL NOT NULL,
                particles TEXT NOT NULL,
                ecal_clusters TEXT NOT NULL,
                hcal_clusters TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')
        
        # Statistics table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS statistics (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER UNIQUE NOT NULL,
                invariant_masses TEXT NOT NULL,
                pt_distribution TEXT NOT NULL,
                energy_sum REAL NOT NULL,
                particle_count INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (event_id) REFERENCES events(event_id)
            )
        ''')
        
        # Detector geometry metadata
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS detector_geometry (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                subdetector_name TEXT UNIQUE NOT NULL,
                color_hex TEXT NOT NULL,
                radius_cm REAL NOT NULL,
                min_eta REAL,
                max_eta REAL,
                description TEXT
            )
        ''')
        
        cursor.execute("PRAGMA table_info(events)")
        columns = {row[1] for row in cursor.fetchall()}
        if 'reconstruction_meta' not in columns:
            cursor.execute('ALTER TABLE events ADD COLUMN reconstruction_meta TEXT')

        conn.commit()
        conn.close()

        logger.info(f"✓ Database initialized: {self.db_path}")
    
    def insert_event(self, event_id: int, collision_energy: float, 
                     particles: List[Dict], ecal_clusters: List[Dict],
                     hcal_clusters: List[Dict], timestamp: str,
                     reconstruction_meta: Optional[Dict] = None) -> int:
        """Insert a single event"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        try:
            cursor.execute('''
                INSERT INTO events 
                (event_id, collision_energy, particles, ecal_clusters, hcal_clusters,
                 timestamp, reconstruction_meta)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (
                event_id,
                collision_energy,
                json.dumps(particles),
                json.dumps(ecal_clusters),
                json.dumps(hcal_clusters),
                timestamp,
                json.dumps(reconstruction_meta) if reconstruction_meta else None
            ))
            conn.commit()
            logger.debug(f"Inserted event {event_id}")
            return cursor.lastrowid
        except sqlite3.IntegrityError:
            logger.warning(f"Event {event_id} already exists")
            return None
        finally:
            conn.close()
    
    def insert_statistics(self, event_id: int, invariant_masses: List[float],
                         pt_distribution: Dict, energy_sum: float,
                         particle_count: int) -> int:
        """Insert pre-computed statistics for an event"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        try:
            cursor.execute('''
                INSERT INTO statistics
                (event_id, invariant_masses, pt_distribution, energy_sum, particle_count)
                VALUES (?, ?, ?, ?, ?)
            ''', (
                event_id,
                json.dumps(invariant_masses),
                json.dumps(pt_distribution),
                energy_sum,
                particle_count
            ))
            conn.commit()
            logger.debug(f"Inserted statistics for event {event_id}")
            return cursor.lastrowid
        finally:
            conn.close()
    
    def get_event(self, event_id: int) -> Optional[Dict]:
        """Get a single event by ID"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT * FROM events WHERE event_id = ?
        ''', (event_id,))
        
        row = cursor.fetchone()
        conn.close()
        
        if row:
            keys = row.keys()
            reco = None
            if 'reconstruction_meta' in keys and row['reconstruction_meta']:
                reco = json.loads(row['reconstruction_meta'])
            return {
                'event_id': row['event_id'],
                'collision_energy': row['collision_energy'],
                'particles': json.loads(row['particles']),
                'ecal_clusters': json.loads(row['ecal_clusters']),
                'hcal_clusters': json.loads(row['hcal_clusters']),
                'timestamp': row['timestamp'],
                'reconstruction_meta': reco,
            }
        return None
    
    def get_all_events_summary(self, limit: Optional[int] = None) -> List[Dict]:
        """Get summary of events (for list endpoint), optionally capped for visualization."""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        query = '''
            SELECT e.event_id, e.collision_energy, e.timestamp, e.reconstruction_meta,
                   (SELECT particle_count FROM statistics s WHERE s.event_id = e.event_id) as particle_count
            FROM events e
            ORDER BY event_id
        '''
        if limit is not None:
            query += f' LIMIT {int(limit)}'

        cursor.execute(query)
        rows = cursor.fetchall()
        conn.close()

        summaries = []
        for row in rows:
            item = dict(row)
            reco = item.pop('reconstruction_meta', None)
            if reco:
                try:
                    reco = json.loads(reco)
                    item['true_energy_gev'] = reco.get('true_energy_gev')
                    item['eta'] = reco.get('eta')
                    item['phi'] = reco.get('phi')
                    item['pt'] = reco.get('pt')
                    item['primary'] = reco.get('primary', 'electron')
                except (json.JSONDecodeError, TypeError):
                    pass
            summaries.append(item)
        return summaries

    def get_visualization_event_ids(self, limit: int) -> List[int]:
        """Return event IDs in the visualization subset (0 .. limit-1)."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            'SELECT event_id FROM events ORDER BY event_id LIMIT ?',
            (int(limit),)
        )
        ids = [row[0] for row in cursor.fetchall()]
        conn.close()
        return ids
    
    def get_statistics(self, event_id: int) -> Optional[Dict]:
        """Get statistics for an event"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('''
            SELECT * FROM statistics WHERE event_id = ?
        ''', (event_id,))
        
        row = cursor.fetchone()
        conn.close()
        
        if row:
            return {
                'event_id': row['event_id'],
                'invariant_masses': json.loads(row['invariant_masses']),
                'pt_distribution': json.loads(row['pt_distribution']),
                'energy_sum': row['energy_sum'],
                'particle_count': row['particle_count']
            }
        return None
    
    def insert_detector_geometry(self, subdetector_configs: List[Dict]):
        """Initialize detector geometry table"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        for config in subdetector_configs:
            try:
                cursor.execute('''
                    INSERT OR REPLACE INTO detector_geometry
                    (subdetector_name, color_hex, radius_cm, min_eta, max_eta, description)
                    VALUES (?, ?, ?, ?, ?, ?)
                ''', (
                    config.get('name'),
                    config.get('color'),
                    config.get('radius_cm'),
                    config.get('min_eta'),
                    config.get('max_eta'),
                    config.get('description')
                ))
            except Exception as e:
                logger.error(f"Error inserting geometry for {config.get('name')}: {e}")
        
        conn.commit()
        conn.close()
        logger.info("✓ Detector geometry initialized")
    
    def get_geometry(self) -> List[Dict]:
        """Get all detector geometry"""
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM detector_geometry ORDER BY radius_cm')
        rows = cursor.fetchall()
        conn.close()
        
        return [dict(row) for row in rows]
    
    def count_events(self) -> int:
        """Total number of events in database"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT COUNT(*) FROM events')
        count = cursor.fetchone()[0]
        conn.close()
        return count
    
    def clear_all(self):
        """Delete all data (for testing)"""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM statistics')
        cursor.execute('DELETE FROM events')
        cursor.execute('DELETE FROM detector_geometry')
        conn.commit()
        conn.close()
        logger.info("Database cleared")
