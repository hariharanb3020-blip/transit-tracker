/**
 * app.js
 * Core logic for the Transit Tracker Dashboard
 */

// Format timestamp to localized readable string (e.g. 10:25:05 AM)
function formatTime(isoString) {
    if (!isoString) return '--';
    const date = new Date(isoString);
    return date.toLocaleTimeString(undefined, { 
        hour: '2-digit', 
        minute: '2-digit', 
        second: '2-digit' 
    });
}

// Maps backend route UUIDs to human readable Line Names
// (Mirrors the config in Flutter app)
const ROUTE_MAP = {
    '12345678-1234-5678-1234-56789abc0042': '42',
    '12345678-1234-5678-1234-56789abc0007': '7',
    '12345678-1234-5678-1234-56789abc0099': '99'
};

function getLineName(uuid) {
    return ROUTE_MAP[uuid.toLowerCase()] || '?';
}

function getQualityClass(quality) {
    const q = quality.toLowerCase();
    if (q === 'good') return 'quality-good';
    if (q === 'fair') return 'quality-fair';
    return 'quality-poor';
}

function getCapacityClass(level) {
    const l = level.toLowerCase();
    if (l === 'light') return 'cap-light';
    if (l === 'moderate') return 'cap-moderate';
    return 'cap-full';
}

async function fetchDashboardData() {
    try {
        // 1. Get list of all active buses
        const busesRes = await fetch('/api/buses');
        if (!busesRes.ok) throw new Error('Failed to fetch buses');
        const busesData = await busesRes.json();
        const buses = busesData.beacons || [];
        
        // 2. Fetch detailed status for each bus concurrently
        const statusPromises = buses.map(uuid => 
            fetch(`/api/bus/${uuid}/status`)
                .then(res => res.json())
                .catch(err => null) // Ignore failed individual fetches
        );
        
        const statuses = (await Promise.all(statusPromises)).filter(s => s !== null);
        
        updateDashboard(statuses);
        
    } catch (error) {
        console.error('Dashboard error:', error);
        document.getElementById('stat-active-buses').textContent = 'ERR';
    } finally {
        document.getElementById('stat-refresh').textContent = new Date().toLocaleTimeString();
    }
}

function updateDashboard(statuses) {
    const grid = document.getElementById('bus-grid');
    const template = document.getElementById('bus-card-template');
    
    // Clear loading state if present
    if (grid.querySelector('.loading-state')) {
        grid.innerHTML = '';
    }
    
    let totalPassengers = 0;
    
    // Sort by line name for consistent ordering
    statuses.sort((a, b) => getLineName(a.beacon_uuid).localeCompare(getLineName(b.beacon_uuid)));

    statuses.forEach((bus, index) => {
        totalPassengers += bus.estimated_passengers;
        
        // Check if card exists, otherwise create it
        let card = document.getElementById(`bus-${bus.beacon_uuid}`);
        let isNew = false;
        
        if (!card) {
            const clone = template.content.cloneNode(true);
            card = clone.querySelector('.bus-card');
            card.id = `bus-${bus.beacon_uuid}`;
            card.style.animationDelay = `${index * 0.1}s`;
            card.classList.add('fade-in');
            isNew = true;
        }
        
        // Update data
        card.querySelector('.route-number').textContent = getLineName(bus.beacon_uuid);
        
        const qBadge = card.querySelector('.quality-text');
        qBadge.textContent = bus.signal_quality;
        card.querySelector('.quality-badge').className = `quality-badge ${getQualityClass(bus.signal_quality)}`;
        
        const capBadge = card.querySelector('.capacity-badge');
        capBadge.textContent = bus.crowdedness_level;
        capBadge.className = `capacity-badge ${getCapacityClass(bus.crowdedness_level)}`;
        
        card.querySelector('.passenger-count').textContent = bus.estimated_passengers;
        
        const lat = bus.latest_latitude.toFixed(4);
        const lon = bus.latest_longitude.toFixed(4);
        card.querySelector('.location-coords').textContent = `${lat}, ${lon}`;
        
        card.querySelector('.last-ping').textContent = formatTime(bus.last_seen);
        card.querySelector('.uuid-footer').textContent = bus.beacon_uuid;
        
        if (isNew) {
            grid.appendChild(card);
        }
    });
    
    // Remove stale cards
    const currentUuids = statuses.map(s => `bus-${s.beacon_uuid}`);
    Array.from(grid.children).forEach(child => {
        if (child.id && !currentUuids.includes(child.id)) {
            child.remove();
        }
    });
    
    // Update top stats
    document.getElementById('stat-active-buses').textContent = statuses.length;
    // We display total inferred passengers across the network in the "Total Pings" spot for better UX
    document.getElementById('stat-total-pings').textContent = totalPassengers; 
}

// Start polling
fetchDashboardData(); // Initial load
setInterval(fetchDashboardData, 3000); // Poll every 3 seconds
