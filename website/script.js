/**
 * MediPulse AI — Client Clinical Gateway & Diagnostic Interface.
 * Communicates with the schema-driven database API and provides dynamic client fallback.
 * Zero hardcoded clinical reference tables, zero in-memory sample medical outcomes.
 */

// Centralized API Base URL (initialized on window before any API function executes)
if (typeof window !== 'undefined') {
    const _defaultApiBase = (
        window.location
        && /^https?:$/i.test(window.location.protocol)
        && window.location.hostname
        && !['localhost', '127.0.0.1'].includes(window.location.hostname)
    )
        ? window.location.origin
        : 'http://127.0.0.1:5000';
    window.API_BASE_URL = (typeof window.API_BASE_URL === 'string' && window.API_BASE_URL.trim())
        ? window.API_BASE_URL.trim().replace(/\/+$/, '')
        : _defaultApiBase;
}

// Global State
let currentAnalysis = null;
let currentFilter = 'all';
let isBackendConnected = false;
let selectedUploadFile = null;
let activeInputTab = 'text';
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

// Dynamic Biomarker Cache populated from database/server
let dynamicBiomarkers = [];

document.addEventListener('DOMContentLoaded', () => {
    initTheme();
    setupDropzone();
    checkBackendHealth();
});

// Theme Management
function initTheme() {
    const themeToggleBtn = document.getElementById('theme-toggle');
    const body = document.body;
    const themeIcon = themeToggleBtn.querySelector('i');

    const savedTheme = localStorage.getItem('medipulse_theme') || 'light';
    if (savedTheme === 'dark') {
        body.setAttribute('data-theme', 'dark');
        themeIcon.classList.replace('fa-moon', 'fa-sun');
    }

    themeToggleBtn.addEventListener('click', () => {
        if (body.hasAttribute('data-theme')) {
            body.removeAttribute('data-theme');
            localStorage.setItem('medipulse_theme', 'light');
            themeIcon.classList.replace('fa-sun', 'fa-moon');
        } else {
            body.setAttribute('data-theme', 'dark');
            localStorage.setItem('medipulse_theme', 'dark');
            themeIcon.classList.replace('fa-moon', 'fa-sun');
        }
    });
}

// System Status Check & Dynamic Metadata Fetch
async function checkBackendHealth() {
    const statusLabel = document.querySelector('#system-status .status-label');
    const statusDot = document.querySelector('#system-status .status-dot');

    try {
        const res = await fetch(`${window.API_BASE_URL}/health`, { method: 'GET', mode: 'cors' });
        if (res.ok) {
            const data = await res.json();
            isBackendConnected = true;
            statusLabel.textContent = `Database Engine: Active (${data.registered_biomarkers} Biomarkers)`;
            if (statusDot) statusDot.style.background = '#10b981';

            // Pre-load registered metrics list
            loadRegisteredMetrics();
            return;
        }
    } catch (err) {
        // Backend offline
    }

    isBackendConnected = false;
    statusLabel.textContent = 'Schema Engine: Standalone Mode';
    if (statusDot) statusDot.style.background = '#3b82f6';
}

async function loadRegisteredMetrics() {
    try {
        const res = await fetch(`${window.API_BASE_URL}/metrics`, { method: 'GET', mode: 'cors' });
        if (res.ok) {
            const data = await res.json();
            dynamicBiomarkers = data.metrics || [];
        }
    } catch (e) {
        // dynamic load error
    }
}

// Input Tabs Switcher
window.switchInputTab = function(tabName) {
    activeInputTab = tabName;
    const btnText = document.getElementById('tab-btn-text');
    const btnFile = document.getElementById('tab-btn-file');
    const contentText = document.getElementById('text-input-container');
    const contentFile = document.getElementById('file-input-container');

    if (tabName === 'text') {
        btnText.classList.add('active');
        btnFile.classList.remove('active');
        contentText.classList.add('active');
        contentFile.classList.remove('active');
    } else {
        btnFile.classList.add('active');
        btnText.classList.remove('active');
        contentFile.classList.add('active');
        contentText.classList.remove('active');
    }
};

// Results Subtab Switcher
window.switchResultTab = function(tabId, element) {
    document.querySelectorAll('.subtab-btn').forEach(btn => btn.classList.remove('active'));
    document.querySelectorAll('.subtab-content').forEach(c => c.classList.remove('active'));

    const btn = element || document.getElementById(`btn-tab-${tabId}`) || Array.from(document.querySelectorAll('.subtab-btn')).find(b => b.getAttribute('onclick')?.includes(tabId));
    if (btn) btn.classList.add('active');

    const targetContent = document.getElementById(`tab-content-${tabId}`);
    if (targetContent) targetContent.classList.add('active');
};

// Clear Report Input
window.clearReportInput = function() {
    document.getElementById('report-text').value = '';
    selectedUploadFile = null;
    const fileInput = document.getElementById('file-input');
    if (fileInput) fileInput.value = '';
    const fileInfo = document.getElementById('selected-file-info');
    if (fileInfo) fileInfo.classList.add('hidden');
    showToast('Input cleared');
};

// Reset Analyser
window.resetAnalyser = function() {
    document.getElementById('result-state').classList.add('hidden');
    const errorState = document.getElementById('error-state');
    if (errorState) errorState.classList.add('hidden');
    document.getElementById('empty-state').classList.remove('hidden');
    document.getElementById('analyser').scrollIntoView({ behavior: 'smooth' });
    showToast('Ready for new report');
};

// File upload / Dropzone handling
function setupDropzone() {
    const dropzone = document.getElementById('file-dropzone');
    const fileInput = document.getElementById('file-input');
    const fileInfo = document.getElementById('selected-file-info');
    const fileNameSpan = document.getElementById('selected-file-name');
    const fileSizeSpan = document.getElementById('selected-file-size');

    ['dragenter', 'dragover'].forEach(eventName => {
        dropzone.addEventListener(eventName, (e) => {
            e.preventDefault();
            dropzone.classList.add('drag-over');
        }, false);
    });

    ['dragleave', 'drop'].forEach(eventName => {
        dropzone.addEventListener(eventName, (e) => {
            e.preventDefault();
            dropzone.classList.remove('drag-over');
        }, false);
    });

    dropzone.addEventListener('drop', (e) => {
        const files = e.dataTransfer.files;
        if (files.length > 0) {
            handleUploadedFile(files[0]);
        }
    });

    fileInput.addEventListener('change', (e) => {
        if (fileInput.files.length > 0) {
            handleUploadedFile(fileInput.files[0]);
        }
    });

    function handleUploadedFile(file) {
        if (file.size > MAX_UPLOAD_BYTES) {
            selectedUploadFile = null;
            fileInput.value = '';
            fileInfo.classList.add('hidden');
            renderErrorState('File Too Large', 'Uploaded document exceeds the 10 MB size limit.');
            showToast('File exceeds 10 MB limit.');
            return;
        }

        selectedUploadFile = file;
        fileNameSpan.textContent = file.name;
        fileSizeSpan.textContent = `(${(file.size / 1024).toFixed(1)} KB)`;
        fileInfo.classList.remove('hidden');
        switchInputTab('file');
        showToast(`Selected ${file.name} for document analysis`);
    }
}

// Core Execution Orchestrator
window.analyzeMedicalReport = async function() {
    const text = document.getElementById('report-text').value.trim();
    const gender = document.getElementById('patient-gender').value;
    const rawAge = document.getElementById('patient-age').value.trim();

    let ageYears = null;
    if (rawAge !== '') {
        const parsedAge = Number(rawAge);
        if (!Number.isFinite(parsedAge) || parsedAge < 18 || parsedAge > 120) {
            renderErrorState('Invalid Patient Age', 'Please enter a valid numeric adult age between 18 and 120 years, or leave the field blank.');
            return;
        }
        ageYears = parsedAge;
    }

    const isFileMode = activeInputTab === 'file' && selectedUploadFile !== null;
    if (!isFileMode && !text) {
        showToast(activeInputTab === 'file' ? 'Please attach a document file to analyze.' : 'Please paste report data or attach a file to analyze.');
        return;
    }

    const emptyState = document.getElementById('empty-state');
    const loadingState = document.getElementById('loading-state');
    const resultState = document.getElementById('result-state');
    const errorState = document.getElementById('error-state');

    emptyState.classList.add('hidden');
    resultState.classList.add('hidden');
    if (errorState) errorState.classList.add('hidden');
    loadingState.classList.remove('hidden');

    try {
        let response;
        if (isFileMode) {
            const formData = new FormData();
            formData.append('file', selectedUploadFile);
            formData.append('gender', gender);
            if (ageYears !== null) {
                formData.append('age_years', String(ageYears));
            }

            response = await fetch(`${window.API_BASE_URL}/analyze-document`, {
                method: 'POST',
                body: formData
            });
        } else {
            const reqPayload = { query: text, gender };
            if (ageYears !== null) {
                reqPayload.age_years = ageYears;
            }
            response = await fetch(`${window.API_BASE_URL}/analyze`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(reqPayload)
            });
        }

        const payload = await response.json().catch(() => ({}));
        if (!response.ok) {
            const errorMsg = (payload.error && payload.error.message)
                ? payload.error.message
                : (typeof payload.error === 'string' ? payload.error : `Request failed with HTTP ${response.status}.`);
            renderErrorState('Document Analysis Rejected', errorMsg);
            return;
        }

        if (isFileMode || payload.clinical_report !== undefined) {
            currentAnalysis = mapDocumentResponseToClientModel(payload);
        } else {
            currentAnalysis = mapBackendResponseToClientModel(payload);
        }
        renderAnalysisResults(currentAnalysis);
    } catch (err) {
        console.error('Backend API connection unavailable:', err);
        renderErrorState(
            'Backend Service Unavailable',
            `Unable to reach the MediPulse Python backend at ${window.API_BASE_URL}. Please start website/app.py and retry.`
        );
    }
};

// Map normalized Backend AnalysisReport schema to UI ViewModel
function mapBackendResponseToClientModel(data) {
    const findings = (data.findings || []).map(f => {
        const rawStatus = (f.status && String(f.status).trim()) ? String(f.status).trim() : 'Inconclusive';
        let statusClass = 'badge-normal';
        let isCritical = f.is_critical || false;
        let isAbnormal = f.is_abnormal || false;

        if (isCritical || rawStatus.includes('Critical')) {
            statusClass = 'badge-danger';
        } else if (rawStatus === 'Mildly Decreased' || f.clinical_category === 'G2') {
            statusClass = 'badge-neutral';
        } else if (isAbnormal || rawStatus === 'Low' || rawStatus === 'Elevated') {
            statusClass = 'badge-warning';
        }

        let displayStatus = rawStatus;
        if (f.clinical_category === 'G2' || rawStatus === 'Mildly Decreased') {
            displayStatus = 'KDIGO G2: Mildly Decreased GFR';
        } else if ((f.metric_id === 'ldl' || f.metric_id === 'cholesterol_total') && rawStatus === 'Elevated') {
            displayStatus = 'Above Desirable Target';
        }

        return {
            metricId: f.metric_id || null,
            name: f.biomarker_name,
            value: f.detected_value !== null ? f.detected_value : 'Inconclusive',
            unit: f.unit,
            rangeText: f.reference_range_text,
            gaugePercent: f.gauge_percent,
            status: rawStatus,
            displayStatus: displayStatus,
            statusClass: statusClass,
            isAbnormal: isAbnormal,
            isCritical: isCritical,
            description: f.clinical_note || '',
            category: f.category,
            clinicalCategory: f.clinical_category || null,
            conversionApplied: f.conversion_applied || null,
            loincCode: f.loinc_code || null,
            sourceLoincCode: f.source_loinc_code || null,
            resolvedLoincCode: f.resolved_loinc_code || f.loinc_code || null,
            loincMappingBasis: f.loinc_mapping_basis || null,
            loincMethodQualifier: f.loinc_method_qualifier || null
        };
    });

    let riskClass = 'badge-normal';
    if (data.critical_metrics > 0 || data.risk_level === 'High') {
        riskClass = 'badge-danger';
    } else if (data.abnormal_metrics > 0 || data.risk_level === 'Medium' || data.risk_level === 'Inconclusive') {
        riskClass = 'badge-warning';
    }

    const legacyIngestionDiags = (data.findings || [])
        .filter(f => f.status === 'Unknown Metric' || f.status === 'Inconclusive')
        .map(f => ({
            category: 'Ingestion',
            code: f.status === 'Unknown Metric' ? 'UNKNOWN_BIOMARKER' : 'INCONCLUSIVE',
            label: f.biomarker_name || 'Unknown',
            valueText: f.detected_value !== null && f.detected_value !== undefined ? String(f.detected_value) : null,
            unit: (f.unit && f.unit !== 'N/A') ? f.unit : null,
            explanation: f.clinical_note || 'Observation could not be clinically evaluated.',
            severity: 'warning',
            location: null
        }));

    return {
        detectedBiomarkers: findings,
        totalCount: data.total_metrics,
        normalCount: data.normal_metrics,
        abnormalCount: data.abnormal_metrics,
        flaggedCount: data.flagged_metrics !== undefined ? data.flagged_metrics : Math.max(0, (data.abnormal_metrics || 0) - (data.critical_metrics || 0)),
        criticalCount: data.critical_metrics,
        categorizedCount: data.categorized_metrics || 0,
        inconclusiveCount: data.inconclusive_metrics || 0,
        score: (data.health_score !== null && data.health_score !== undefined) ? data.health_score : '--',
        riskText: data.risk_description || data.risk_level,
        riskClass: riskClass,
        narrative: data.clinical_narrative,
        kidneyComplementarySummary: data.kidney_complementary_summary || null,
        recommendations: {
            diet: data.dietary_recommendations || [],
            activity: data.activity_recommendations || [],
            avoid: data.contraindications_to_avoid || []
        },
        doctorQuestions: data.physician_escalations || [],
        documentMeta: {
            format: 'TEXT',
            processingStatus: data.status === 'inconclusive' ? 'INCONCLUSIVE' : 'EVALUATED',
            extractionStatus: 'SUCCESS',
            validCount: Math.max(0, (data.normal_metrics || 0) + (data.abnormal_metrics || 0) + (data.categorized_metrics || 0)),
            ineligibleCount: data.inconclusive_metrics || 0,
            extractionDiagnostics: [],
            ingestionDiagnostics: legacyIngestionDiags
        }
    };
}

function formatSourceLocation(loc) {
    if (!loc || typeof loc !== 'object') return null;
    const parts = [];
    if (loc.page_number !== null && loc.page_number !== undefined) parts.push(`Page ${loc.page_number}`);
    if (loc.line_number !== null && loc.line_number !== undefined) parts.push(`Line ${loc.line_number}`);
    if (loc.row_number !== null && loc.row_number !== undefined) parts.push(`Row ${loc.row_number}`);
    return parts.length > 0 ? parts.join(', ') : null;
}

function mapDocumentResponseToClientModel(envelope) {
    const baseModel = envelope.clinical_report
        ? mapBackendResponseToClientModel(envelope.clinical_report)
        : {
            detectedBiomarkers: [],
            totalCount: 0,
            normalCount: 0,
            abnormalCount: 0,
            flaggedCount: 0,
            criticalCount: 0,
            categorizedCount: 0,
            inconclusiveCount: 0,
            score: '--',
            riskText: 'No Eligible Clinical Observations',
            riskClass: 'badge-warning',
            narrative: 'No observations met the clinical ingestion validation threshold (IngestionStatus.VALID). Review the extraction and ingestion diagnostics below.',
            recommendations: { diet: [], activity: [], avoid: [] },
            doctorQuestions: []
        };

    const extractionDiagnostics = (envelope.extraction_diagnostics || []).map(d => ({
        category: 'Extraction',
        code: d.diagnostic_code || 'EXTRACTION_DIAGNOSTIC',
        label: null,
        valueText: null,
        unit: null,
        explanation: d.diagnostic_message || '',
        severity: (d.severity || 'warning').toLowerCase(),
        location: formatSourceLocation(d.source_location)
    }));

    if (extractionDiagnostics.length === 0 && envelope.error && envelope.error.message) {
        extractionDiagnostics.push({
            category: 'Extraction',
            code: envelope.error.code || 'EXTRACTION_ERROR',
            label: null,
            valueText: null,
            unit: null,
            explanation: envelope.error.message,
            severity: 'error',
            location: null
        });
    }

    const ingestionDiagnostics = (envelope.ingestion_diagnostics || []).map(d => ({
        category: 'Ingestion',
        code: d.ingestion_status || 'REJECTED',
        label: d.raw_label || 'Observation',
        valueText: d.original_value_text !== null && d.original_value_text !== undefined ? String(d.original_value_text) : null,
        unit: d.original_unit || null,
        explanation: d.reason || '',
        severity: 'warning',
        location: formatSourceLocation(d.source_location)
    }));

    const eligibleCount = envelope.eligible_observation_count || 0;
    const extractedCount = envelope.extracted_observation_count || 0;
    baseModel.documentMeta = {
        format: envelope.detected_format || 'unknown',
        processingStatus: envelope.document_processing_status || 'unknown',
        extractionStatus: envelope.extraction_status || 'unknown',
        validCount: eligibleCount,
        ineligibleCount: Math.max(0, extractedCount - eligibleCount),
        extractionDiagnostics,
        ingestionDiagnostics
    };

    return baseModel;
}

function renderErrorState(title, message) {
    const emptyState = document.getElementById('empty-state');
    const loadingState = document.getElementById('loading-state');
    const resultState = document.getElementById('result-state');
    const errorState = document.getElementById('error-state');

    if (emptyState) emptyState.classList.add('hidden');
    if (loadingState) loadingState.classList.add('hidden');
    if (resultState) resultState.classList.add('hidden');
    if (errorState) {
        document.getElementById('error-state-title').textContent = title;
        document.getElementById('error-state-message').textContent = message;
        errorState.classList.remove('hidden');
    }
    showToast(message);
}

function renderDiagnosticItems(containerEl, items) {
    containerEl.innerHTML = '';
    items.forEach(item => {
        const card = document.createElement('div');
        card.className = 'diagnostic-item';

        const catClass = item.category === 'Extraction' ? 'diag-cat-extraction' : 'diag-cat-ingestion';
        const sev = (item.severity || 'warning').toLowerCase();
        const sevClass = sev === 'error' ? 'diag-severity-error' : (sev === 'info' ? 'diag-severity-info' : 'diag-severity-warning');

        const metaParts = [];
        if (item.label) metaParts.push(`<span><strong>Label:</strong> ${escapeHtml(item.label)}</span>`);
        if (item.valueText !== null && item.valueText !== undefined) {
            const valStr = item.unit ? `${item.valueText} ${item.unit}` : `${item.valueText}`;
            metaParts.push(`<span><strong>Extracted value:</strong> ${escapeHtml(valStr)}</span>`);
        }
        if (item.location) metaParts.push(`<span><strong>Location:</strong> ${escapeHtml(item.location)}</span>`);

        card.innerHTML = `
            <div class="diagnostic-item-top">
                <span class="diag-badge ${catClass}">${escapeHtml(item.category)}</span>
                <span class="diag-badge ${sevClass}">${escapeHtml(sev)}</span>
                <span class="diag-code">${escapeHtml(item.code)}</span>
            </div>
            ${metaParts.length > 0 ? `<div class="diag-meta-row">${metaParts.join('')}</div>` : ''}
            <p class="diag-explanation">${escapeHtml(item.explanation)}</p>
        `;
        containerEl.appendChild(card);
    });
}

// DOM Rendering
function renderAnalysisResults(analysis) {
    const loadingState = document.getElementById('loading-state');
    const resultState = document.getElementById('result-state');
    const errorState = document.getElementById('error-state');

    loadingState.classList.add('hidden');
    if (errorState) errorState.classList.add('hidden');
    resultState.classList.remove('hidden');

    const diagPanel = document.getElementById('diagnostics-panel');
    if (diagPanel) {
        const meta = analysis.documentMeta || {
            format: 'TEXT',
            processingStatus: 'EVALUATED',
            extractionStatus: 'SUCCESS',
            validCount: analysis.totalCount || 0,
            ineligibleCount: 0,
            extractionDiagnostics: [],
            ingestionDiagnostics: []
        };
        diagPanel.classList.remove('hidden');

        const badge = document.getElementById('diag-status-badge');
        badge.textContent = meta.processingStatus;
        badge.className = `risk-badge ${meta.validCount > 0 && meta.ineligibleCount === 0 ? 'badge-normal' : 'badge-warning'}`;

        document.getElementById('diag-summary-text').textContent =
            `Format: ${String(meta.format).toUpperCase()} | Extraction: ${meta.extractionStatus} | Eligible: ${meta.validCount} | Ineligible/Rejected: ${meta.ineligibleCount}`;

        const extList = meta.extractionDiagnostics || [];
        const ingList = meta.ingestionDiagnostics || [];

        const extSection = document.getElementById('extraction-diagnostics-section');
        const ingSection = document.getElementById('ingestion-diagnostics-section');
        const emptyDiagState = document.getElementById('diagnostics-empty-state');

        if (extList.length > 0) {
            extSection.classList.remove('hidden');
            renderDiagnosticItems(document.getElementById('extraction-diagnostics-list'), extList);
        } else {
            extSection.classList.add('hidden');
        }

        if (ingList.length > 0) {
            ingSection.classList.remove('hidden');
            renderDiagnosticItems(document.getElementById('ingestion-diagnostics-list'), ingList);
        } else {
            ingSection.classList.add('hidden');
        }

        if (extList.length === 0 && ingList.length === 0) {
            emptyDiagState.classList.remove('hidden');
        } else {
            emptyDiagState.classList.add('hidden');
        }
    }

    document.getElementById('res-health-score').textContent = analysis.score;
    document.getElementById('res-total-markers').textContent = analysis.totalCount;
    document.getElementById('res-normal-markers').textContent = analysis.normalCount;
    document.getElementById('res-abnormal-markers').textContent = analysis.flaggedCount !== undefined ? analysis.flaggedCount : analysis.abnormalCount;
    document.getElementById('res-critical-markers').textContent = analysis.criticalCount;
    const catEl = document.getElementById('res-categorized-markers');
    if (catEl) catEl.textContent = analysis.categorizedCount || 0;
    const incEl = document.getElementById('res-inconclusive-markers');
    if (incEl) incEl.textContent = analysis.inconclusiveCount || 0;

    const riskBadge = document.getElementById('res-risk-badge');
    riskBadge.className = `risk-badge ${analysis.riskClass}`;
    riskBadge.innerHTML = `<i class="fa-solid ${analysis.criticalCount > 0 ? 'fa-triangle-exclamation' : 'fa-circle-check'}"></i> ${analysis.riskText}`;

    const narrativeEl = document.getElementById('res-narrative-summary');
    narrativeEl.textContent = analysis.narrative;
    if (analysis.kidneyComplementarySummary) {
        const ks = analysis.kidneyComplementarySummary;
        const summaryNote = document.createElement('div');
        summaryNote.className = 'badge badge-neutral';
        summaryNote.style.display = 'block';
        summaryNote.style.marginTop = '0.6rem';
        summaryNote.style.whiteSpace = 'normal';
        summaryNote.textContent = `eGFR Category: ${ks.egfr_category} | Albuminuria Category: ${ks.uacr_category} — ${ks.note}`;
        narrativeEl.appendChild(summaryNote);
    }
    document.getElementById('res-timestamp').innerHTML = `<i class="fa-regular fa-clock"></i> ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`;

    document.getElementById('count-all').textContent = analysis.totalCount;
    document.getElementById('count-flagged').textContent = analysis.abnormalCount;
    document.getElementById('count-normal').textContent = analysis.normalCount;

    renderBiomarkersTable(analysis.detectedBiomarkers, currentFilter);

    renderList('rec-diet-list', analysis.recommendations.diet, 'fa-carrot');
    renderList('rec-activity-list', analysis.recommendations.activity, 'fa-check');
    renderList('rec-avoid-list', analysis.recommendations.avoid, 'fa-triangle-exclamation');

    const docQList = document.getElementById('doctor-questions-list');
    docQList.innerHTML = '';
    analysis.doctorQuestions.forEach(q => {
        const li = document.createElement('li');
        li.className = 'doctor-q-item';
        li.innerHTML = `<i class="fa-solid fa-circle-question"></i> <span>${q}</span>`;
        docQList.appendChild(li);
    });

    initChatAssistant(analysis);
    document.getElementById('results-panel').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    showToast('Medical report analysis complete');
}

function renderList(elementId, items, iconClass) {
    const el = document.getElementById(elementId);
    el.innerHTML = '';
    items.forEach(item => {
        const li = document.createElement('li');
        li.innerHTML = `<i class="fa-solid ${iconClass}"></i> <span>${item}</span>`;
        el.appendChild(li);
    });
}

function renderBiomarkersTable(markers, filter) {
    const tbody = document.getElementById('biomarkers-table-body');
    tbody.innerHTML = '';

    const filtered = markers.filter(m => {
        if (filter === 'flagged') return m.isAbnormal;
        if (filter === 'normal') return !m.isAbnormal;
        return true;
    });

    if (filtered.length === 0) {
        tbody.innerHTML = `<tr><td colspan="5" style="text-align: center; padding: 2rem; color: var(--text-muted);">No biomarkers match the selected filter.</td></tr>`;
        return;
    }

    filtered.forEach(m => {
        const tr = document.createElement('tr');
        tr.innerHTML = `
            <td class="marker-name-cell">
                <strong>${escapeHtml(m.name)}</strong>${m.clinicalCategory ? ` <span class="badge badge-neutral">${escapeHtml(/^(G[1-5]|A[1-3])$/.test(m.clinicalCategory) ? `KDIGO Category: ${m.clinicalCategory}` : m.clinicalCategory)}</span>` : ''}${m.sourceLoincCode ? ` <small class="text-muted">[Source LOINC ${escapeHtml(m.sourceLoincCode)}${m.loincMethodQualifier ? ` · ${escapeHtml(m.loincMethodQualifier)}` : ''}]</small>` : (m.resolvedLoincCode ? ` <small class="text-muted">[Mapped LOINC ${escapeHtml(m.resolvedLoincCode)}${m.loincMappingBasis ? ` · ${escapeHtml(m.loincMappingBasis)}` : ''}]</small>` : '')}
                <span class="marker-desc-sub">${escapeHtml(m.description)}</span>
            </td>
            <td class="marker-value-cell">
                <span class="${m.isCritical ? 'text-danger' : (m.isAbnormal ? 'text-warning' : 'text-normal')}">${m.value}</span>
                <small class="text-muted">${escapeHtml(m.unit)}</small>${(m.conversionApplied && m.conversionApplied.original_unit) ? (m.unit === m.conversionApplied.original_unit ? `<br><small class="text-muted">(Approx. converted: ${escapeHtml(String(m.conversionApplied.converted_value ?? ''))} ${escapeHtml(m.conversionApplied.target_unit || '')})</small>` : `<br><small class="text-muted">(Reported: ${escapeHtml(String(m.conversionApplied.original_value ?? ''))} ${escapeHtml(m.conversionApplied.original_unit)})</small>`) : ''}
            </td>
            <td>
                <span class="text-muted" style="font-size: 0.82rem;">${escapeHtml(m.rangeText)}</span>
            </td>
            <td>
                <div class="range-meter-wrapper" title="Value position: ${m.gaugePercent}%">
                    <div class="range-meter-track">
                        <div class="meter-seg-low"></div>
                        <div class="meter-seg-normal"></div>
                        <div class="meter-seg-high"></div>
                    </div>
                    <div class="range-meter-pip" style="left: ${m.gaugePercent}%;"></div>
                </div>
            </td>
            <td>
                <span class="badge ${m.statusClass}">${escapeHtml(m.displayStatus || m.status)}</span>
            </td>
        `;
        tbody.appendChild(tr);
    });
}

window.filterBiomarkers = function(filterType, element) {
    currentFilter = filterType;
    document.querySelectorAll('.filter-pill').forEach(p => p.classList.remove('active'));
    const pill = element || document.getElementById(`filter-${filterType}`);
    if (pill) pill.classList.add('active');

    if (currentAnalysis) {
        renderBiomarkersTable(currentAnalysis.detectedBiomarkers, filterType);
    }
};

// Chat Assistant Interface
function initChatAssistant(analysis) {
    const chatBox = document.getElementById('chat-messages');
    chatBox.innerHTML = `
        <div class="chat-msg msg-ai">
            <div class="msg-avatar"><i class="fa-solid fa-user-doctor"></i></div>
            <div class="msg-bubble">
                Report parsed with <strong>${analysis.totalCount} observation(s)</strong>.
                ${analysis.abnormalCount > 0 ? `Flagged ${analysis.abnormalCount} parameter(s) requiring review.` : 'All indexed parameters appear within reference intervals.'}
                Ask any question regarding your findings or protocol recommendations.
            </div>
        </div>
    `;
}

window.sendChatMessage = function() {
    const input = document.getElementById('chat-input');
    const msg = input.value.trim();
    if (!msg) return;

    input.value = '';
    const chatBox = document.getElementById('chat-messages');

    const userDiv = document.createElement('div');
    userDiv.className = 'chat-msg msg-user';
    userDiv.innerHTML = `
        <div class="msg-avatar"><i class="fa-solid fa-user"></i></div>
        <div class="msg-bubble">${escapeHtml(msg)}</div>
    `;
    chatBox.appendChild(userDiv);
    chatBox.scrollTop = chatBox.scrollHeight;

    setTimeout(() => {
        const responseText = `Regarding your inquiry on "${escapeHtml(msg)}": All clinical guidelines and reference intervals are queried directly from the active evidence-based database. Please review flagged parameters with your healthcare provider for clinical confirmation.`;
        const aiDiv = document.createElement('div');
        aiDiv.className = 'chat-msg msg-ai';
        aiDiv.innerHTML = `
            <div class="msg-avatar"><i class="fa-solid fa-user-doctor"></i></div>
            <div class="msg-bubble">${responseText}</div>
        `;
        chatBox.appendChild(aiDiv);
        chatBox.scrollTop = chatBox.scrollHeight;
    }, 300);
};

window.printReportSummary = function() {
    window.print();
};

window.copySummaryToClipboard = function() {
    if (!currentAnalysis) return;
    const text = `MEDIPULSE AI — CLINICAL REPORT SUMMARY
Internal Rule-Based Summary Score (Unvalidated): ${currentAnalysis.score}/100 (${currentAnalysis.riskText})
Evaluated Markers: ${currentAnalysis.totalCount} (Normal: ${currentAnalysis.normalCount}, Flagged: ${currentAnalysis.abnormalCount})

CLINICAL NARRATIVE:
${currentAnalysis.narrative}

PHYSICIAN QUESTIONS:
${currentAnalysis.doctorQuestions.map(q => '- ' + q).join('\n')}
`;
    navigator.clipboard.writeText(text).then(() => {
        showToast('Summary copied to clipboard!');
    }).catch(() => {
        showToast('Unable to copy to clipboard');
    });
};

function showToast(message) {
    const toast = document.getElementById('toast');
    document.getElementById('toast-message').textContent = message;
    toast.classList.remove('hidden');
    setTimeout(() => {
        toast.classList.add('hidden');
    }, 2800);
}

function escapeHtml(text) {
    if (!text) return '';
    const map = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;' };
    return String(text).replace(/[&<>"']/g, m => map[m]);
}

window.toggleFaq = function(element) {
    const item = element.parentElement;
    item.classList.toggle('active');
};

// =========================================================================
// PHASE 4.2.4.5: LONGITUDINAL KIDNEY HISTORY (100% BACKEND-DRIVEN)
// =========================================================================

window.createLongitudinalCase = async function() {
    try {
        const res = await fetch(`${window.API_BASE_URL}/cases`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({})
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error?.message || 'Unable to create case workspace');
            return;
        }
        document.getElementById('long-case-id').value = data.case_id;
        document.getElementById('long-case-token').value = data.case_token;
        showToast(`Created case ${data.case_id}`);
        await window.loadLongitudinalKidneyHistory();
    } catch {
        showToast('Backend API unreachable for case creation');
    }
};

window.saveCurrentKidneyFindingsToCase = async function() {
    const caseId = document.getElementById('long-case-id')?.value.trim();
    const token = document.getElementById('long-case-token')?.value.trim();
    const specDate = document.getElementById('long-specimen-date')?.value.trim();
    if (!caseId || !token) {
        showToast('Case ID and Case Token are required');
        return;
    }
    if (!specDate) {
        showToast('Explicit Specimen Collection Date (YYYY-MM-DD) is required');
        return;
    }
    if (!currentAnalysis || !Array.isArray(currentAnalysis.detectedBiomarkers)) {
        showToast('Analyze a report with eGFR or uACR first');
        return;
    }
    const kidneyFindings = currentAnalysis.detectedBiomarkers.filter(
        m => (m.metricId === 'egfr' || m.metricId === 'uacr') && m.clinicalCategory
    );
    if (kidneyFindings.length === 0) {
        showToast('No conclusive eGFR or uACR findings in current report');
        return;
    }
    const observations = kidneyFindings.map(m => ({
        metric_id: m.metricId,
        original_value: m.value,
        original_unit: m.unit,
        specimen_date: specDate,
        source_loinc_code: m.sourceLoincCode || null,
        resolved_loinc_code: m.resolvedLoincCode || null,
        loinc_mapping_basis: m.loincMappingBasis || null,
        loinc_method_qualifier: m.loincMethodQualifier || null,
        clinical_category: m.clinicalCategory
    }));
    try {
        const res = await fetch(`${window.API_BASE_URL}/cases/${encodeURIComponent(caseId)}/observations`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-Case-Token': token },
            body: JSON.stringify({ observations })
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error?.message || 'Unable to save kidney observations');
            return;
        }
        const dupMsg = data.duplicate_count > 0 ? ` (${data.duplicate_count} duplicate skipped)` : '';
        showToast(`Saved ${data.added_count} observation(s)${dupMsg}`);
        await window.loadLongitudinalKidneyHistory();
    } catch {
        showToast('Unable to save observations to backend');
    }
};

window.loadLongitudinalKidneyHistory = async function() {
    const caseId = document.getElementById('long-case-id')?.value.trim();
    const token = document.getElementById('long-case-token')?.value.trim();
    if (!caseId || !token) return;
    try {
        const res = await fetch(`${window.API_BASE_URL}/cases/${encodeURIComponent(caseId)}/kidney-history`, {
            headers: { 'X-Case-Token': token }
        });
        const data = await res.json();
        if (!res.ok) {
            showToast(data.error?.message || 'Unable to load kidney history');
            return;
        }
        renderLongitudinalKidneyHistory(data.observations || [], data.chronicity_evaluation || null);
    } catch {
        showToast('Unable to fetch longitudinal kidney history');
    }
};

function renderLongitudinalKidneyHistory(observations, evaluation) {
    const emptyEl = document.getElementById('longitudinal-empty-state');
    const sumEl = document.getElementById('longitudinal-summary-box');
    const egfrEl = document.getElementById('longitudinal-egfr-box');
    const uacrEl = document.getElementById('longitudinal-uacr-box');
    if (!emptyEl || !sumEl || !egfrEl || !uacrEl) return;

    if (!evaluation || observations.length === 0) {
        emptyEl.classList.remove('hidden');
        sumEl.classList.add('hidden');
        egfrEl.classList.add('hidden');
        uacrEl.classList.add('hidden');
        return;
    }

    emptyEl.classList.add('hidden');
    sumEl.classList.remove('hidden');
    const egfrEv = evaluation.egfr_evidence || {};
    const uacrEv = evaluation.uacr_evidence || {};
    sumEl.innerHTML = `
        <div class="badge badge-neutral" style="display:block; white-space:normal; padding:0.75rem;">
            <strong>Overall Evidence Status:</strong> ${escapeHtml(evaluation.overall_status)}<br>
            <span>${escapeHtml(evaluation.summary_statement)}</span><br>
            <small class="text-muted">Observations: ${evaluation.total_observations} | Earliest: ${escapeHtml(evaluation.earliest_valid_observation || 'N/A')} | Latest: ${escapeHtml(evaluation.latest_valid_observation || 'N/A')} | Span: ${evaluation.time_span_days !== null ? evaluation.time_span_days + ' days' : 'N/A'}</small><br>
            <small class="text-muted">eGFR Persistence: ${escapeHtml(egfrEv.status || 'N/A')} | uACR Persistence: ${escapeHtml(uacrEv.status || 'N/A')}</small>
        </div>
    `;

    const egfrObs = observations.filter(o => o.metric_id === 'egfr');
    if (egfrObs.length > 0) {
        egfrEl.classList.remove('hidden');
        const trText = (egfrEv.trend && egfrEv.trend.comparable)
            ? `Descriptive Change: ${egfrEv.trend.absolute_change} ${egfrEv.trend.unit}` + (egfrEv.trend.percent_change !== null ? ` (${egfrEv.trend.percent_change}%)` : '')
            : (egfrEv.trend?.reason || 'Single observation');
        egfrEl.innerHTML = `<h5>eGFR History (${escapeHtml(trText)})</h5>` +
            `<ul class="rec-bullet-list">${egfrObs.map(o => `<li>${escapeHtml(o.specimen_date || 'Undated')}: <strong>${o.original_value} ${escapeHtml(o.original_unit)}</strong> — KDIGO ${escapeHtml(o.clinical_category || '')}</li>`).join('')}</ul>`;
    } else {
        egfrEl.classList.add('hidden');
    }

    const uacrObs = observations.filter(o => o.metric_id === 'uacr');
    if (uacrObs.length > 0) {
        uacrEl.classList.remove('hidden');
        const trText = (uacrEv.trend && uacrEv.trend.comparable)
            ? `Descriptive Change: ${uacrEv.trend.absolute_change} ${uacrEv.trend.unit}` + (uacrEv.trend.percent_change !== null ? ` (${uacrEv.trend.percent_change}%)` : '')
            : (uacrEv.trend?.reason || 'Single observation');
        uacrEl.innerHTML = `<h5>uACR History (${escapeHtml(trText)})</h5>` +
            `<ul class="rec-bullet-list">${uacrObs.map(o => `<li>${escapeHtml(o.specimen_date || 'Undated')}: <strong>${o.original_value} ${escapeHtml(o.original_unit)}</strong> — KDIGO ${escapeHtml(o.clinical_category || '')} (${o.source_loinc_code ? 'Source LOINC ' + escapeHtml(o.source_loinc_code) : 'Mapped LOINC ' + escapeHtml(o.resolved_loinc_code || '')})</li>`).join('')}</ul>`;
    } else {
        uacrEl.classList.add('hidden');
    }
}
