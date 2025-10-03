import csv
import json
from datetime import datetime
from math import radians, sin, cos, sqrt, atan2

def load_data_from_json(file_path):
    """Load data from a JSON file."""
    try:
        with open(file_path, 'r') as f:
            data = json.load(f)
        # The data is nested under a single unknown key
        return list(data.values())
    except (FileNotFoundError, json.JSONDecodeError) as e:
        print(f"Error loading {file_path}: {e}")
        return []

def haversine(lon1, lat1, lon2, lat2):
    """
    Calculate the great circle distance in kilometers between two points 
    on the earth (specified in decimal degrees). Returns infinity if coordinates are invalid.
    """
    if any(v is None for v in [lon1, lat1, lon2, lat2]):
        return float('inf')
    lon1, lat1, lon2, lat2 = map(radians, [lon1, lat1, lon2, lat2])
    dlon = lon2 - lon1 
    dlat = lat2 - lat1 
    a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
    c = 2 * atan2(sqrt(a), sqrt(1-a)) 
    r = 6371 # Radius of earth in kilometers.
    return c * r

def parse_iso_datetime(timestamp_str):
    """Safely parse a datetime string and format as ISO 8601, returning empty string on failure."""
    if not timestamp_str:
        return ''
    try:
        return datetime.strptime(timestamp_str, '%Y-%m-%d %H:%M:%S').isoformat() + 'Z'
    except (ValueError, TypeError):
        return ''

def convert_to_camtrap_dp():
    """
    Load data from JSON files, transform it, and write it to CSV files.
    """
    print("Loading data from JSON files...")
    deployments_data = load_data_from_json('mongo_exports/samples_deploymentlocations.json')
    media_data = load_data_from_json('mongo_exports/samples_cameratrapmedias.json')
    observations_data = load_data_from_json('mongo_exports/samples_observations.json')
    print(f"Loaded {len(deployments_data)} deployments, {len(media_data)} media files, and {len(observations_data)} observations.")

    # --- Data Linking ---
    # NOTE: Linking media to deployments using the closest geographical location as a fallback
    # due to the absence of a direct foreign key. This is a "best judgment" assumption and
    # may not be accurate for all datasets.
    media_to_deployment = {}
    for med in media_data:
        media_location = med.get('exifData', {}).get('location')
        if not media_location or not isinstance(media_location, list) or len(media_location) != 2:
            continue

        closest_deployment_id = None
        min_dist = float('inf')

        for dep in deployments_data:
            dep_coords = dep.get('location', {}).get('coordinates')
            if not dep_coords or not isinstance(dep_coords, list) or len(dep_coords) != 2:
                continue
            
            dist = haversine(media_location[0], media_location[1], dep_coords[0], dep_coords[1])
            if dist < min_dist:
                min_dist = dist
                closest_deployment_id = dep.get('_id')
        
        if closest_deployment_id:
            media_to_deployment[med.get('mediaID')] = closest_deployment_id

    # --- Process Deployments ---
    print("Processing deployments...")
    processed_deployments = []
    media_by_deployment = {dep.get('_id'): [] for dep in deployments_data}
    for med in media_data:
        dep_id = media_to_deployment.get(med.get('mediaID'))
        if dep_id:
            media_by_deployment.setdefault(dep_id, []).append(med)

    for dep in deployments_data:
        media_for_deployment = media_by_deployment.get(dep.get('_id'), [])
        timestamps = [datetime.strptime(m['timestamp'], '%Y-%m-%d %H:%M:%S') for m in media_for_deployment if m.get('timestamp')]
        
        deployment_start = min(timestamps).isoformat() + 'Z' if timestamps else ''
        deployment_end = max(timestamps).isoformat() + 'Z' if timestamps else ''

        processed_deployments.append({
            'deploymentID': dep.get('_id'), 'locationID': dep.get('_id'),
            'locationName': dep.get('locationName'),
            'longitude': dep.get('location', {}).get('coordinates', [None, None])[0],
            'latitude': dep.get('location', {}).get('coordinates', [None, None])[1],
            'deploymentStart': deployment_start, 'deploymentEnd': deployment_end,
            'deploymentTags': '|'.join(dep.get('tags', [])), 'deploymentComments': dep.get('notes'),
            'coordinateUncertainty': '', 'setupBy': '', 'cameraID': '', 'cameraModel': '',
            'cameraDelay': '', 'cameraHeight': '', 'cameraDepth': '', 'cameraTilt': '',
            'cameraHeading': '', 'detectionDistance': '', 'timestampIssues': '', 'baitUse': '',
            'featureType': '', 'habitat': '', 'deploymentGroups': '',
        })
    print(f"Processed {len(processed_deployments)} deployments.")

    # --- Process Media ---
    print("Processing media...")
    processed_media = []
    for med in media_data:
        processed_media.append({
            'mediaID': med.get('mediaID'),
            'deploymentID': media_to_deployment.get(med.get('mediaID'), ''),
            'timestamp': parse_iso_datetime(med.get('timestamp')),
            'filePath': med.get('filePath'), 'filePublic': med.get('filePublic'),
            'fileName': med.get('fileName'), 'fileMediatype': med.get('fileMediatype'),
            'exifData': json.dumps(med.get('exifData')), 'favorite': med.get('favorite'),
            'mediaComments': '', 'captureMethod': '',
        })
    print(f"Processed {len(processed_media)} media files.")

    # --- Process Observations ---
    print("Processing observations...")
    processed_observations = []
    for obs in observations_data:
        media_id = obs.get('mediaId')
        deployment_id = media_to_deployment.get(media_id, '')
        processed_observations.append({
            'observationID': obs.get('_id'), 'deploymentID': deployment_id, 'mediaID': media_id,
            'eventStart': parse_iso_datetime(obs.get('eventStart')),
            'eventEnd': parse_iso_datetime(obs.get('eventEnd')),
            'observationLevel': obs.get('observationLevel'), 'observationType': obs.get('observationType'),
            'scientificName': obs.get('scientificName'), 'count': obs.get('count'),
            'eventID': '', 'cameraSetupType': '', 'lifeStage': '', 'sex': '', 'behavior': '',
            'individualID': '', 'individualPositionRadius': '', 'individualPositionAngle': '', 'individualSpeed': '',
            'bboxX': '', 'bboxY': '', 'bboxWidth': '', 'bboxHeight': '', 'classificationMethod': '',
            'classifiedBy': '', 'classificationTimestamp': '', 'classificationProbability': '', 'observationTags': '',
            'observationComments': '',
        })
    print(f"Processed {len(processed_observations)} observations.")

    # --- Write CSV Files ---
    if processed_deployments:
        print("Writing deployments.csv...")
        with open('deployments.csv', 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=processed_deployments[0].keys())
            writer.writeheader()
            writer.writerows(processed_deployments)
        print("deployments.csv written successfully.")
    
    if processed_media:
        print("Writing media.csv...")
        with open('media.csv', 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=processed_media[0].keys())
            writer.writeheader()
            writer.writerows(processed_media)
        print("media.csv written successfully.")

    if processed_observations:
        print("Writing observations.csv...")
        with open('observations.csv', 'w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=processed_observations[0].keys())
            writer.writeheader()
            writer.writerows(processed_observations)
        print("observations.csv written successfully.")

if __name__ == "__main__":
    convert_to_camtrap_dp()