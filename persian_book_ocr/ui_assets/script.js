document.addEventListener('DOMContentLoaded', function () {
    fetch('/api/data', { cache: 'no-store' })
        .then(response => {
            if (!response.ok) {
                throw new Error(`HTTP error! status: ${response.status}`);
            }
            return response.json();
        })
        .then(data => {
            window.loadedPagesMap = new Map();
            for (const item of data) {
                window.loadedPagesMap.set(item.id, item);
            }
            displayData(data);
        })
        .catch(error => {
            console.error('Error loading JSON data:', error);
            setStatus('Failed to load JSON data.', true);
        });
});

function setStatus(message, isError = false) {
    const el = document.getElementById('statusMessage');
    if (!el) return;
    el.textContent = message;
    el.className = isError ? 'status-message error' : 'status-message ok';
}

function displayData(data) {
    for (const item of data) {
        const parentDiv = document.getElementById(item.id);
        if (parentDiv) {
            const childDiv = parentDiv.querySelector('.box');
            const checkbox = parentDiv.querySelector('input[type="checkbox"]');

            childDiv.innerHTML = (item.content || '').replace(/\n/g, '<br>');
            if (checkbox) {
                checkbox.checked = Boolean(item.isChecked);
            }
        } else {
            console.warn(`Element with ID ${item.id} not found.`);
        }
    }
    scrollToFirstUnchecked();
}

function collectDataJson() {
    const data = [];
    const parentDivs = document.querySelectorAll('.row');
    parentDivs.forEach(parentDiv => {
        const childDiv = parentDiv.querySelector('.box');
        const checkbox = parentDiv.querySelector('input[type="checkbox"]');
        const id = parentDiv.id;

        const originalItem = window.loadedPagesMap ? window.loadedPagesMap.get(id) : {};

        data.push({
            ...originalItem,
            id: id,
            // Remove all HTML tags except <br> and convert <br> back to \n for saving in JSON
            content: childDiv.innerHTML.replace(/<br\s*\/?>/gi, '\n').replace(/<\/?[^>]+(>|$)/g, ''),
            isChecked: checkbox ? checkbox.checked : false
        });
    });

    return JSON.stringify(data, null, 4);
}

window.onbeforeunload = function () {
    const jsonData = collectDataJson();
    navigator.sendBeacon('/api/save', new Blob([jsonData], { type: 'application/json' }));
};

async function saveFile() {
    const jsonData = collectDataJson();
    setStatus('Saving...');
    try {
        const response = await fetch('/api/save', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: jsonData
        });
        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }
        setStatus('Saved');
        return true;
    } catch (error) {
        console.error('Error saving data:', error);
        setStatus('Save failed!', true);
        return false;
    }
}

async function stitchFile() {
    const saved = await saveFile();
    if (!saved) return;

    setStatus('Stitching...');
    try {
        const response = await fetch('/api/stitch', { method: 'POST' });
        if (!response.ok) {
            throw new Error(`HTTP error! status: ${response.status}`);
        }
        const result = await response.json();
        setStatus(`Saved & stitched -> ${result.output}`);
    } catch (error) {
        console.error('Error stitching file:', error);
        setStatus('Stitch failed!', true);
    }
}

function scrollToFirstUnchecked() {
    const checkboxes = document.querySelectorAll('input[type="checkbox"]');
    for (const checkbox of checkboxes) {
        if (!checkbox.checked) {
            const row = checkbox.closest('.row') || checkbox;
            row.scrollIntoView({ behavior: 'smooth', block: 'start' });
            break;
        }
    }
}
