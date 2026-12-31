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

function escapeHtml(text) {
    return text
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;');
}

function escapeRegExp(str) {
    return str.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
}

function renderContentWithHighlights(item) {
    let html = escapeHtml(item.content || '');
    const lines = Array.isArray(item.lines) ? item.lines : [];
    const seen = new Set();

    for (const ln of lines) {
        const unsure = Array.isArray(ln.unsure) ? ln.unsure : [];
        const hasBox = Array.isArray(ln.box) && ln.box.length === 4;
        const confPct = typeof ln.conf === 'number' ? `${Math.round(ln.conf * 100)}%` : '';
        const fullText = ln.text || '';
        const totalLen = Math.max(1, fullText.length);

        for (const span of unsure) {
            if (!Array.isArray(span) || span.length < 2) continue;
            const rawWord = fullText.slice(span[0], span[1]).trim();
            if (!rawWord || rawWord.length < 2 || seen.has(rawWord)) continue;
            seen.add(rawWord);

            let boxStr = '';
            if (hasBox) {
                const [lx0, ly0, lx1, ly1] = ln.box;
                const lineW = lx1 - lx0;
                const pad = Math.max(4, lineW * 0.012);
                // RTL mapping: index 0 starts at right edge (lx1) and moves left toward lx0
                const wx1 = Math.min(lx1, Math.round(lx1 - (span[0] / totalLen) * lineW + pad));
                const wx0 = Math.max(lx0, Math.round(lx1 - (span[1] / totalLen) * lineW - pad));
                boxStr = `${wx0},${ly0},${wx1},${ly1}`;
            }

            const escapedWord = escapeHtml(rawWord);
            const re = new RegExp(`(?<!<[^>]*)` + escapeRegExp(escapedWord));
            const title = confPct ? `Line confidence: ${confPct} (uncertain word)` : 'Uncertain word';
            html = html.replace(
                re,
                `<span class="unsure-word" data-box="${boxStr}" data-orig="${escapedWord}" title="${title}">${escapedWord}</span>`
            );
        }
    }

    // Render Markdown **bold** and *italic* visually in the editor without
    // colliding with escaped literal asterisks (\*) or footnote asterisks.
    html = html
        .replace(/\\\*/g, '\uE000')
        .replace(/\*\*(?!\s)([^\n*]+?)(?<!\s)\*\*/g, '<strong>$1</strong>')
        .replace(/(^|[\s«(\[>])(?<!\*)\*(?!\s|\*)([^\n*]+?)(?<!\s)\*(?!\*)/g, '$1<em>$2</em>')
        .replace(/\uE000/g, '*');

    return html.replace(/\n/g, '<br>');
}

function formatSelection(command) {
    const sel = window.getSelection();
    if (!sel || sel.rangeCount === 0) return;
    const node = sel.anchorNode;
    const el = node && (node.nodeType === 1 ? node : node.parentElement);
    if (!el || !el.closest('.box')) return;
    document.execCommand(command, false, null);
}

function bindOverlayHandlers(parentDiv) {
    const boxEl = parentDiv.querySelector('.box');
    const imgEl = parentDiv.querySelector('.image-wrap img');
    const overlay = parentDiv.querySelector('.bbox-overlay');
    const checkbox = parentDiv.querySelector('input[type="checkbox"]');
    if (!boxEl || !imgEl || !overlay) return;

    const showBox = (target) => {
        if (parentDiv.classList.contains('checked')) {
            overlay.style.display = 'none';
            return;
        }
        const span = target.closest('.unsure-word');
        if (!span || !span.dataset.box || !imgEl.naturalWidth || !imgEl.naturalHeight) {
            overlay.style.display = 'none';
            return;
        }
        const [x0, y0, x1, y1] = span.dataset.box.split(',').map(Number);
        overlay.style.left = `${(x0 / imgEl.naturalWidth) * 100}%`;
        overlay.style.top = `${(y0 / imgEl.naturalHeight) * 100}%`;
        overlay.style.width = `${((x1 - x0) / imgEl.naturalWidth) * 100}%`;
        overlay.style.height = `${((y1 - y0) / imgEl.naturalHeight) * 100}%`;
        overlay.style.display = 'block';
    };

    boxEl.addEventListener('mouseover', (e) => showBox(e.target));
    boxEl.addEventListener('click', (e) => showBox(e.target));
    boxEl.addEventListener('contextmenu', (e) => {
        const span = e.target.closest('.unsure-word');
        if (!span || parentDiv.classList.contains('checked')) return;
        e.preventDefault();
        span.classList.remove('unsure-word');
        span.removeAttribute('data-box');
        span.removeAttribute('title');
        overlay.style.display = 'none';
    });
    boxEl.addEventListener('mouseleave', () => {
        overlay.style.display = 'none';
    });
    boxEl.addEventListener('keydown', (e) => {
        if ((e.ctrlKey || e.metaKey) && !e.altKey) {
            const k = e.key.toLowerCase();
            if (k === 'b') {
                e.preventDefault();
                document.execCommand('bold', false, null);
            } else if (k === 'i') {
                e.preventDefault();
                document.execCommand('italic', false, null);
            }
        }
    });
    boxEl.addEventListener('input', () => {
        boxEl.querySelectorAll('.unsure-word').forEach(span => {
            if (span.textContent !== span.dataset.orig) {
                span.classList.remove('unsure-word');
                span.removeAttribute('data-box');
                span.removeAttribute('title');
            }
        });
    });

    if (checkbox) {
        checkbox.addEventListener('change', () => {
            parentDiv.classList.toggle('checked', checkbox.checked);
            if (checkbox.checked) {
                overlay.style.display = 'none';
            }
        });
    }
}

function displayData(data) {
    for (const item of data) {
        const parentDiv = document.getElementById(item.id);
        if (parentDiv) {
            const childDiv = parentDiv.querySelector('.box');
            const checkbox = parentDiv.querySelector('input[type="checkbox"]');
            const isChecked = Boolean(item.isChecked);

            parentDiv.classList.toggle('checked', isChecked);
            childDiv.innerHTML = renderContentWithHighlights(item);
            bindOverlayHandlers(parentDiv);
            if (checkbox) {
                checkbox.checked = isChecked;
            }
        } else {
            console.warn(`Element with ID ${item.id} not found.`);
        }
    }
    scrollToFirstUnchecked();
}

function wrapMarkdownLines(text, marker) {
    return text
        .split('\n')
        .map(part => {
            const trimmed = part.trim();
            if (!trimmed) return part;
            const leading = part.match(/^\s*/)[0];
            const trailing = part.match(/\s*$/)[0];
            return `${leading}${marker}${trimmed}${marker}${trailing}`;
        })
        .join('\n');
}

function domToMarkdown(node) {
    if (node.nodeType === Node.TEXT_NODE) {
        return (node.nodeValue || '').replace(/\*/g, '\\*');
    }
    if (node.nodeType !== Node.ELEMENT_NODE) {
        return '';
    }

    const tag = node.tagName.toUpperCase();
    if (tag === 'BR') {
        return '\n';
    }

    let inner = '';
    for (const child of node.childNodes) {
        inner += domToMarkdown(child);
    }

    const fw = node.style ? node.style.fontWeight : '';
    const fs = node.style ? node.style.fontStyle : '';
    const isBold = tag === 'STRONG' || tag === 'B' || fw === 'bold' || Number(fw) >= 600;
    const isItalic = tag === 'EM' || tag === 'I' || fs === 'italic';

    if (isBold) inner = wrapMarkdownLines(inner, '**');
    if (isItalic) inner = wrapMarkdownLines(inner, '*');

    if (tag === 'DIV' || tag === 'P') {
        return `\n${inner}`;
    }
    return inner;
}

function extractPlainText(childDiv) {
    let out = '';
    childDiv.childNodes.forEach((child, idx) => {
        let chunk = domToMarkdown(child);
        if (idx === 0 && chunk.startsWith('\n') && (child.tagName === 'DIV' || child.tagName === 'P')) {
            chunk = chunk.slice(1);
        }
        out += chunk;
    });
    return out;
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
            content: extractPlainText(childDiv),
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
