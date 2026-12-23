/**
 * Media Depot - Frontend Application
 */

// ===== State =====
const state = {
    currentPage: 'home',
    drawerOpen: false,
    tasks: [], // { id, shareText, shareUrl, status, title, thumbnailPath, postId, createdAt }
    posts: {
        items: [],
        page: 1,
        hasMore: true,
        loading: false,
    },
    jobs: {
        items: [],
        page: 1,
        hasMore: true,
        loading: false,
        expandedIds: new Set(),
        filters: { status: '', platform: '' },
    },
    dedup: {
        candidate: null,
        keepId: null,
        skipped: [],
        lastDecision: null, // The one decision Z undoes: { action: 'merge' | 'distinct' | 'skip', candidate_id, ... }
        saving: false,
        loading: false,
        loadId: 0,
        revealHeld: false,
        revealLatched: false,
        difference: false,
        zoom: { scale: 1, x: 0, y: 0 },
        dragFrom: null, // Last cursor position while panning a zoomed-in image
    },
    platformsList: [],
    currentPost: null,
    currentMediaIndex: 0,
    pollingIntervals: {},
};

// ===== DOM Elements =====
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

const elements = {
    // Navigation
    navItems: $$('.nav-item[data-page]'),
    settingsBtn: $('#settings-btn'),
    
    // Pages
    pageHome: $('#page-home'),
    pageLibrary: $('#page-library'),
    
    // Home
    shareInput: $('#share-input'),
    submitBtn: $('#submit-btn'),
    
    // Tasks Drawer
    tasksDrawer: $('#tasks-drawer'),
    tasksList: $('#tasks-list'),
    drawerToggle: $('#drawer-toggle'),
    closeDrawerBtn: $('#close-drawer-btn'),
    clearAllTasksBtn: $('#clear-all-tasks-btn'),
    taskCount: $('#task-count'),
    
    // Library
    libraryContent: $('.library-content'),
    postsGrid: $('#posts-grid'),
    loadMoreBtn: $('#load-more-btn'),
    platformFilter: $('#platform-filter'),
    typeFilter: $('#type-filter'),
    searchInput: $('#search-input'),

    // Jobs
    jobsContent: $('#jobs-content'),
    jobsList: $('#jobs-list'),
    jobsLoadMoreBtn: $('#jobs-load-more-btn'),
    jobTimeFilter: $('#job-time-filter'),
    jobSearchInput: $('#job-search-input'),
    jobDateFrom: $('#job-date-from'),
    jobDateTo: $('#job-date-to'),
    jobsRefreshBtn: $('#jobs-refresh-btn'),

    // Dedup
    dedupBadge: $('#dedup-badge'),
    dedupRemaining: $('#dedup-remaining'),
    dedupEmpty: $('#dedup-empty'),
    dedupTask: $('#dedup-task'),
    dedupStage: $('#dedup-stage'),
    dedupLayers: $('#dedup-layers'),
    dedupStageLabel: $('#dedup-stage-label'),
    dedupWarning: $('#dedup-warning'),
    dedupCards: $('#dedup-cards'),
    dedupMergeBtn: $('#dedup-merge-btn'),
    dedupDistinctBtn: $('#dedup-distinct-btn'),
    dedupSkipBtn: $('#dedup-skip-btn'),
    dedupNotice: $('#dedup-notice'),
    dedupNoticeText: $('#dedup-notice-text'),
    dedupUndoBtn: $('#dedup-undo-btn'),

    // Media Modal
    mediaModal: $('#media-modal'),
    modalClose: $('#modal-close'),
    mediaViewer: $('#media-viewer'),
    mediaInfo: $('#media-info'),
    mediaNav: $('#media-nav'),
    mediaPrev: $('#media-prev'),
    mediaNext: $('#media-next'),
    mediaCounter: $('#media-counter'),
    creatorAvatar: $('#creator-avatar'),
    creatorName: $('#creator-name'),
    postTitle: $('#post-title'),
    
    // Settings Modal
    settingsModal: $('#settings-modal'),
    settingsClose: $('#settings-close'),
    themeSelect: $('#theme-select'),
    dedupThreshold: $('#dedup-threshold'),
    dedupThresholdValue: $('#dedup-threshold-value'),
    
    // Thumbnail Preview
    thumbnailPreview: $('#thumbnail-preview'),
};

// ===== Initialization =====
document.addEventListener('DOMContentLoaded', () => {
    initTheme();
    initNavigation();
    initHomeInput();
    initDrawer();
    initLibrary();
    initJobs();
    initDedup();
    initModals();
    initDeleteHandlers();
    loadTasksFromStorage();

    // Handle initial page based on URL
    const path = window.location.pathname;
    if (path === '/library') {
        switchPage('library', false);
    } else if (path === '/jobs') {
        switchPage('jobs', false);
    } else if (path === '/dedup') {
        switchPage('dedup', false);
    }
    
    // Handle browser back/forward
    window.addEventListener('popstate', (e) => {
        const page = e.state?.page || 'home';
        switchPage(page, false);
    });
});

// ===== Theme =====
function initTheme() {
    const savedTheme = localStorage.getItem('theme') || 'light';
    const systemDark = window.matchMedia('(prefers-color-scheme: dark)');
    const applyTheme = (theme) => {
        const resolved = theme === 'system' ? (systemDark.matches ? 'dark' : 'light') : theme;
        document.documentElement.setAttribute('data-theme', resolved);
    };
    applyTheme(savedTheme);
    elements.themeSelect.value = savedTheme;
    systemDark.addEventListener('change', () => applyTheme(elements.themeSelect.value));
    
    elements.themeSelect.addEventListener('change', (e) => {
        const theme = e.target.value;
        applyTheme(theme);
        localStorage.setItem('theme', theme);
    });
}

// ===== Navigation =====
function initNavigation() {
    elements.navItems.forEach((item) => {
        item.addEventListener('click', (e) => {
            e.preventDefault();
            const page = item.dataset.page;
            switchPage(page);
        });
    });
}

function switchPage(page, updateUrl = true) {
    state.currentPage = page;
    
    // Update nav items
    elements.navItems.forEach((item) => {
        item.classList.toggle('active', item.dataset.page === page);
    });
    
    // Update pages
    $$('.page').forEach((p) => p.classList.remove('active'));
    $(`#page-${page}`).classList.add('active');
    
    // Show/hide drawer toggle based on page
    if (page === 'home') {
        elements.drawerToggle.classList.remove('hidden');
    } else {
        elements.drawerToggle.classList.add('hidden');
        closeDrawer();
    }
    
    // Update URL
    if (updateUrl) {
        const url = page === 'home' ? '/' : `/${page}`;
        history.pushState({ page }, '', url);
    }
    
    // Load library data when switching to library page
    if (page === 'library' && state.posts.items.length === 0) {
        loadPosts(true);
        loadPlatforms();
    }

    // Load jobs data when switching to jobs page
    if (page === 'jobs' && state.jobs.items.length === 0) {
        loadJobs(true);
        if (state.platformsList.length === 0) loadPlatforms();
    }

    // Always fetch a fresh task: downloads keep adding them in the background
    if (page === 'dedup') {
        loadNextDedupTask();
    } else {
        refreshDedupBadge();
    }
}

// ===== Home Input =====
function initHomeInput() {
    const { shareInput, submitBtn } = elements;
    
    // Auto-resize textarea
    shareInput.addEventListener('input', () => {
        shareInput.style.height = 'auto';
        shareInput.style.height = Math.min(shareInput.scrollHeight, 160) + 'px';
        
        // Enable/disable submit button
        submitBtn.disabled = !shareInput.value.trim();
    });
    
    // Submit on Enter (without Shift)
    shareInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            if (!submitBtn.disabled) {
                handleSubmit();
            }
        }
    });
    
    submitBtn.addEventListener('click', handleSubmit);
}

async function handleSubmit() {
    const { shareInput, submitBtn } = elements;
    const inputText = shareInput.value.trim();
    
    if (!inputText) return;
    
    // Split by newlines and filter empty lines
    const lines = inputText.split('\n').map(line => line.trim()).filter(line => line.length > 0 && /https?:\/\//.test(line));
    
    if (lines.length === 0) return;
    
    submitBtn.disabled = true;
    
    let hasSuccess = false;
    let hasError = false;
    
    // Submit each line as a separate task
    for (const shareText of lines) {
        try {
            const response = await fetch('/api/download', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ share: shareText }),
            });
            
            if (!response.ok) {
                console.error('Submit error for line:', shareText, `HTTP ${response.status}`);
                hasError = true;
                continue;
            }
            
            const data = await response.json();

            // Create task entry
            const task = {
                id: data.id,
                shareText: shareText,
                status: data.status,
                title: null,
                thumbnailPath: null,
                postId: null,
                createdAt: new Date().toISOString(),
            };
            
            addTask(task);
            hasSuccess = true;
            
            // Start polling for this task
            startPolling(task.id);
            
        } catch (err) {
            console.error('Submit error for line:', shareText, err);
            hasError = true;
        }
    }
    
    if (hasSuccess) {
        openDrawer();
        // Clear input
        shareInput.value = '';
        shareInput.style.height = 'auto';
    }
    
    if (hasError && !hasSuccess) {
        showNotification('Failed to submit. Please try again.', 'error');
    } else if (hasError && hasSuccess) {
        showNotification('Some links failed to submit', 'error');
    }
    
    submitBtn.disabled = true;
}

// ===== Tasks Drawer =====
function initDrawer() {
    elements.drawerToggle.addEventListener('click', toggleDrawer);
    elements.closeDrawerBtn.addEventListener('click', closeDrawer);
    elements.clearAllTasksBtn.addEventListener('click', clearAllTasks);

    // Event delegation for task items
    elements.tasksList.addEventListener('click', handleTasksListClick);
    elements.tasksList.addEventListener('mouseover', handleTasksListMouseOver);
    elements.tasksList.addEventListener('mouseout', handleTasksListMouseOut);
    elements.tasksList.addEventListener('mousemove', handleTasksListMouseMove);
}

let currentHoveredTask = null;

function handleTasksListClick(e) {
    // Check if delete button was clicked
    const deleteBtn = e.target.closest('.task-delete-btn');
    if (deleteBtn) {
        e.stopPropagation();
        const taskId = deleteBtn.dataset.taskId;
        deleteTask(taskId);
        return;
    }

    // Check if task item was clicked
    const taskItem = e.target.closest('.task-item');
    if (taskItem) {
        const postId = taskItem.dataset.postId;
        const isCompleted = taskItem.classList.contains('completed');
        if (postId && postId !== '' && isCompleted) {
            openPostModal(parseInt(postId));
        }
    }
}

function handleTasksListMouseOver(e) {
    const taskItem = e.target.closest('.task-item');
    if (!taskItem) return;

    // If same task, do nothing
    if (taskItem === currentHoveredTask) return;

    // Hide previous preview if any
    if (currentHoveredTask) {
        hideThumbnailPreview();
    }

    currentHoveredTask = taskItem;
    const thumbnail = taskItem.dataset.thumbnail;

    // Show thumbnail preview if available
    if (thumbnail && thumbnail !== '') {
        showThumbnailPreview(thumbnail, e);
    }
}

function handleTasksListMouseOut(e) {
    const relatedTarget = e.relatedTarget;

    // Hide preview if mouse leaves the tasks list entirely
    if (!relatedTarget || !elements.tasksList.contains(relatedTarget)) {
        currentHoveredTask = null;
        hideThumbnailPreview();
        return;
    }

    // Hide preview if moving to a different task or outside any task
    const newTaskItem = relatedTarget.closest('.task-item');
    if (currentHoveredTask && newTaskItem !== currentHoveredTask) {
        // Only hide if the new task doesn't have a thumbnail (mouseover will show it otherwise)
        if (!newTaskItem) {
            currentHoveredTask = null;
            hideThumbnailPreview();
        }
    }
}

function handleTasksListMouseMove(e) {
    if (!currentHoveredTask) return;

    const thumbnail = currentHoveredTask.dataset.thumbnail;
    if (thumbnail && thumbnail !== '') {
        moveThumbnailPreview(e);
    }
}

function toggleDrawer() {
    if (state.drawerOpen) {
        closeDrawer();
    } else {
        openDrawer();
    }
}

function openDrawer() {
    state.drawerOpen = true;
    elements.tasksDrawer.classList.add('open');
    elements.drawerToggle.classList.add('hidden');
    
    if (state.currentPage === 'home') {
        document.querySelector('.main-content').classList.add('drawer-open');
    }
}

function closeDrawer() {
    state.drawerOpen = false;
    elements.tasksDrawer.classList.remove('open');
    
    if (state.currentPage === 'home') {
        elements.drawerToggle.classList.remove('hidden');
    }
    
    document.querySelector('.main-content').classList.remove('drawer-open');
}

function addTask(task) {
    // Add to beginning of array
    state.tasks.unshift(task);
    saveTasksToStorage();
    renderTasks();
    updateTaskCount();
}

function updateTask(taskId, updates) {
    const task = state.tasks.find((t) => t.id === taskId);
    if (!task) return;

    // Check if any values actually changed
    const hasChanges = Object.keys(updates).some((key) => task[key] !== updates[key]);
    if (!hasChanges) return;

    Object.assign(task, updates);
    saveTasksToStorage();

    // Update specific DOM element instead of full re-render
    updateTaskElement(taskId, task);
}

function updateTaskElement(taskId, task) {
    const taskItem = elements.tasksList.querySelector(`[data-task-id="${taskId}"]`);
    if (!taskItem) {
        // Task element not found, do full re-render
        renderTasks();
        return;
    }

    // Update status class
    taskItem.className = `task-item ${task.status}`;

    // Update data attributes
    taskItem.dataset.postId = task.postId || '';
    taskItem.dataset.thumbnail = task.thumbnailPath || '';

    // Update status icon
    const statusDiv = taskItem.querySelector('.task-status');
    if (statusDiv) {
        statusDiv.className = `task-status ${task.status}`;
        statusDiv.innerHTML = getStatusIcon(task.status);
    }

    // Update title (add if now present, wasn't before)
    const contentDiv = taskItem.querySelector('.task-content');
    if (contentDiv) {
        const existingTitle = contentDiv.querySelector('.task-title');
        if (task.title && !existingTitle) {
            const titleDiv = document.createElement('div');
            titleDiv.className = 'task-title';
            titleDiv.textContent = task.title;
            contentDiv.insertBefore(titleDiv, contentDiv.firstChild);
        } else if (task.title && existingTitle) {
            existingTitle.textContent = task.title;
        }

        // Update share URL if changed
        const textDiv = contentDiv.querySelector('.task-text');
        if (textDiv && task.shareUrl) {
            textDiv.textContent = task.shareUrl;
        }
    }
}

function renderTasks() {
    const { tasksList } = elements;
    
    if (state.tasks.length === 0) {
        tasksList.innerHTML = `
            <div class="posts-empty">
                <svg width="48" height="48" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">
                    <circle cx="12" cy="12" r="10"/>
                    <path d="M8 14s1.5 2 4 2 4-2 4-2"/>
                    <line x1="9" y1="9" x2="9.01" y2="9"/>
                    <line x1="15" y1="9" x2="15.01" y2="9"/>
                </svg>
                <p>No recent tasks</p>
            </div>
        `;
        return;
    }
    
    tasksList.innerHTML = state.tasks.map((task) => `
        <div class="task-item ${task.status}"
             data-task-id="${task.id}"
             data-post-id="${task.postId || ''}"
             data-thumbnail="${task.thumbnailPath || ''}">
            <button class="task-delete-btn" data-task-id="${task.id}" title="Delete task">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <line x1="18" y1="6" x2="6" y2="18"/>
                    <line x1="6" y1="6" x2="18" y2="18"/>
                </svg>
            </button>
            <div class="task-header">
                <div class="task-status ${task.status}">
                    ${getStatusIcon(task.status)}
                </div>
                <div class="task-content">
                    ${task.title ? `<div class="task-title">${escapeHtml(task.title)}</div>` : ''}
                    <div class="task-text">${escapeHtml(task.shareUrl || task.shareText)}</div>
                    <div class="task-time">${formatTime(task.createdAt)}</div>
                </div>
            </div>
        </div>
    `).join('');
}

function getStatusIcon(status) {
    const icons = {
        pending: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="12" cy="12" r="10"/>
        </svg>`,
        processing: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M12 2v4M12 18v4M4.93 4.93l2.83 2.83M16.24 16.24l2.83 2.83M2 12h4M18 12h4M4.93 19.07l2.83-2.83M16.24 7.76l2.83-2.83"/>
        </svg>`,
        completed: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/>
            <polyline points="22 4 12 14.01 9 11.01"/>
        </svg>`,
        failed: `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
            <circle cx="12" cy="12" r="10"/>
            <line x1="15" y1="9" x2="9" y2="15"/>
            <line x1="9" y1="9" x2="15" y2="15"/>
        </svg>`,
    };
    return icons[status] || icons.pending;
}

function updateTaskCount() {
    const activeCount = state.tasks.filter((t) => t.status === 'pending' || t.status === 'processing').length;
    const { taskCount } = elements;

    if (activeCount > 0) {
        taskCount.textContent = activeCount;
        taskCount.style.display = 'flex';
    } else {
        taskCount.style.display = 'none';
    }
}

function deleteTask(taskId) {
    // Stop polling if active
    stopPolling(taskId);

    // Remove from state (compare as strings to handle type mismatch)
    state.tasks = state.tasks.filter((t) => String(t.id) !== String(taskId));
    saveTasksToStorage();
    renderTasks();
    updateTaskCount();
}

function clearAllTasks() {
    // Stop all polling
    Object.keys(state.pollingIntervals).forEach((taskId) => stopPolling(taskId));

    // Clear all tasks
    state.tasks = [];
    saveTasksToStorage();
    renderTasks();
    updateTaskCount();
}

// ===== Task Polling =====
function startPolling(taskId) {
    if (state.pollingIntervals[taskId]) return;
    
    state.pollingIntervals[taskId] = setInterval(() => pollTask(taskId), 1000);
}

function stopPolling(taskId) {
    if (state.pollingIntervals[taskId]) {
        clearInterval(state.pollingIntervals[taskId]);
        delete state.pollingIntervals[taskId];
    }
}

async function pollTask(taskId) {
    try {
        const response = await fetch(`/api/download/${taskId}`);
        if (!response.ok) {
            stopPolling(taskId);
            return;
        }
        
        const data = await response.json();
        const task = state.tasks.find((t) => t.id === taskId);
        
        if (!task) {
            stopPolling(taskId);
            return;
        }
        
        // Update task with new data
        const updates = {
            status: data.status,
        };

        // Capture share_url from response if available
        if (data.share_url && !task.shareUrl) {
            updates.shareUrl = data.share_url;
        }

        // If we have a post_id, fetch post details for title and thumbnail
        if (data.post_id && !task.postId) {
            updates.postId = data.post_id;
            fetchPostDetails(taskId, data.post_id);
        }

        updateTask(taskId, updates);
        updateTaskCount();

        // Stop polling if completed or failed
        if (data.status === 'completed' || data.status === 'failed' || data.status === 'canceled') {
            stopPolling(taskId);

            // Re-fetch post details: the thumbnail path can change during the download, when the
            // first carousel image turns out to be the same file (or is the fallback thumbnail)
            const updatedTask = state.tasks.find((t) => t.id === taskId);
            if (data.status === 'completed' && updatedTask?.postId) {
                fetchPostDetails(taskId, updatedTask.postId);
            }
        }
        
    } catch (err) {
        console.error('Polling error:', err);
    }
}

async function fetchPostDetails(taskId, postId) {
    try {
        const response = await fetch(`/api/posts/${postId}`);
        if (!response.ok) return;

        const post = await response.json();
        updateTask(taskId, {
            title: post.title || post.caption_text,
            thumbnailPath: post.thumbnail_path,
        });
    } catch (err) {
        console.error('Fetch post details error:', err);
    }
}

// ===== Library =====
function initLibrary() {
    elements.loadMoreBtn.addEventListener('click', () => loadPosts(false));
    
    // Filters
    elements.platformFilter.addEventListener('change', () => loadPosts(true));
    elements.typeFilter.addEventListener('change', () => loadPosts(true));
    
    // Debounced search
    let searchTimeout;
    elements.searchInput.addEventListener('input', () => {
        clearTimeout(searchTimeout);
        searchTimeout = setTimeout(() => loadPosts(true), 300);
    });
    
    // Infinite scroll
    if (elements.libraryContent) {
        elements.libraryContent.addEventListener('scroll', handleLibraryScroll);
    }
}

function handleLibraryScroll() {
    const container = elements.libraryContent;
    if (!container) return;
    
    // Check if we're near the bottom (within 300px)
    const { scrollTop, scrollHeight, clientHeight } = container;
    const distanceFromBottom = scrollHeight - scrollTop - clientHeight;
    
    if (distanceFromBottom < 300 && !state.posts.loading && state.posts.hasMore) {
        loadPosts(false);
    }
}

async function loadPlatforms() {
    try {
        const response = await fetch('/api/platforms');
        const platforms = await response.json();
        
        state.platformsList = platforms;

        const { platformFilter } = elements;
        platformFilter.innerHTML = '<option value="">All Platforms</option>';
        platforms.forEach((p) => {
            const opt = document.createElement('option');
            opt.value = p.name;
            opt.textContent = p.display_name;
            platformFilter.appendChild(opt);
        });
    } catch (err) {
        console.error('Load platforms error:', err);
    }
}

async function loadPosts(reset = false) {
    if (state.posts.loading) return;
    
    if (reset) {
        state.posts.page = 1;
        state.posts.items = [];
        state.posts.hasMore = true;
    }
    
    if (!state.posts.hasMore) return;
    
    state.posts.loading = true;
    
    try {
        const params = new URLSearchParams({
            page: state.posts.page.toString(),
            per_page: '24',
        });
        
        const platform = elements.platformFilter.value;
        const postType = elements.typeFilter.value;
        const search = elements.searchInput.value.trim();
        
        if (platform) params.append('platform', platform);
        if (postType) params.append('post_type', postType);
        if (search) params.append('search', search);
        
        const response = await fetch(`/api/posts?${params}`);
        
        if (!response.ok) {
            const errorText = await response.text();
            console.error('Load posts error response:', errorText);
            showNotification('Failed to load posts', 'error');
            return;
        }
        
        const data = await response.json();
        
        state.posts.items = reset ? data.posts : [...state.posts.items, ...data.posts];
        state.posts.hasMore = data.has_more;
        state.posts.page++;
        
        renderPosts();
        
    } catch (err) {
        console.error('Load posts error:', err);
        showNotification('Failed to load posts', 'error');
    } finally {
        state.posts.loading = false;
    }
}

function renderPosts() {
    const { postsGrid, loadMoreBtn } = elements;
    
    if (state.posts.items.length === 0) {
        postsGrid.innerHTML = `
            <div class="posts-empty" style="grid-column: 1 / -1;">
                <svg width="64" height="64" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1">
                    <rect x="3" y="3" width="18" height="18" rx="2" ry="2"/>
                    <circle cx="8.5" cy="8.5" r="1.5"/>
                    <polyline points="21 15 16 10 5 21"/>
                </svg>
                <p>No posts yet</p>
            </div>
        `;
        loadMoreBtn.style.display = 'none';
        return;
    }
    
    postsGrid.innerHTML = state.posts.items.map((post) => {
        const thumbnailSrc = post.thumbnail_path ? `/media/${post.thumbnail_path}` : '';
        const displayTitle = post.title || post.caption_text || 'Untitled';

        return `
        <div class="post-card" data-post-id="${post.id}">
            <img class="post-thumbnail"
                 src="${thumbnailSrc}"
                 alt="${escapeHtml(post.title || 'Post')}"
                 loading="lazy"
                 onerror="this.style.display='none'">
            <div class="post-info">
                <div class="post-card-title">${escapeHtml(displayTitle)}</div>
                <div class="post-meta">
                    <span class="platform-badge">${post.platform.display_name}</span>
                    <span>@${escapeHtml(post.creator.display_name || post.creator.username || 'Unknown')}</span>
                </div>
            </div>
        </div>
    `;
    }).join('');
    
    // Add click handlers
    postsGrid.querySelectorAll('.post-card').forEach((card) => {
        card.addEventListener('click', () => {
            const postId = parseInt(card.dataset.postId);
            openPostModal(postId);
        });
    });
    
    loadMoreBtn.style.display = state.posts.hasMore ? 'block' : 'none';
}

// ===== Jobs =====
function initJobs() {
    elements.jobsLoadMoreBtn.addEventListener('click', () => loadJobs(false));
    elements.jobTimeFilter.addEventListener('change', () => {
        const custom = elements.jobTimeFilter.value === 'custom';
        elements.jobDateFrom.style.display = custom ? '' : 'none';
        elements.jobDateTo.style.display = custom ? '' : 'none';
        loadJobs(true);
    });
    elements.jobDateFrom.addEventListener('change', () => loadJobs(true));
    elements.jobDateTo.addEventListener('change', () => loadJobs(true));
    elements.jobsRefreshBtn.addEventListener('click', () => loadJobs(true));

    // Debounced search
    let jobSearchTimeout;
    elements.jobSearchInput.addEventListener('input', () => {
        clearTimeout(jobSearchTimeout);
        jobSearchTimeout = setTimeout(() => loadJobs(true), 300);
    });

    // Infinite scroll
    elements.jobsContent.addEventListener('scroll', handleJobsScroll);

    // Delegated clicks: rows re-render, so bind once on the container
    elements.jobsList.addEventListener('click', handleJobsListClick);
}

function handleJobsScroll() {
    closeJobsFilterPopover();
    const container = elements.jobsContent;
    const { scrollTop, scrollHeight, clientHeight } = container;
    const distanceFromBottom = scrollHeight - scrollTop - clientHeight;

    if (distanceFromBottom < 300 && !state.jobs.loading && state.jobs.hasMore) {
        loadJobs(false);
    }
}

async function loadJobs(reset = false) {
    if (state.jobs.loading) return;

    if (reset) {
        state.jobs.page = 1;
        state.jobs.items = [];
        state.jobs.hasMore = true;
        state.jobs.expandedIds.clear();
    }

    if (!state.jobs.hasMore) return;

    state.jobs.loading = true;

    try {
        const params = new URLSearchParams({
            page: state.jobs.page.toString(),
            per_page: '25',
        });

        const { status, platform } = state.jobs.filters;
        if (status) params.append('status', status);
        if (platform) params.append('platform', platform);

        const search = elements.jobSearchInput.value.trim();
        if (search) params.append('search', search);

        const TIME_PRESETS_MS = {
            minute: 60 * 1000,
            hour: 60 * 60 * 1000,
            day: 24 * 60 * 60 * 1000,
            week: 7 * 24 * 60 * 60 * 1000,
            month: 30 * 24 * 60 * 60 * 1000,
        };
        const preset = elements.jobTimeFilter.value;
        if (preset === 'custom') {
            const dateFrom = elements.jobDateFrom.value;
            const dateTo = elements.jobDateTo.value;
            // Local-midnight bounds; the "to" day is included in full
            if (dateFrom) params.append('created_after', new Date(`${dateFrom}T00:00:00`).toISOString());
            if (dateTo) {
                const before = new Date(`${dateTo}T00:00:00`);
                before.setDate(before.getDate() + 1);
                params.append('created_before', before.toISOString());
            }
        } else if (preset) {
            params.append('created_after', new Date(Date.now() - TIME_PRESETS_MS[preset]).toISOString());
        }

        const response = await fetch(`/api/jobs?${params}`);

        if (!response.ok) {
            const errorText = await response.text();
            console.error('Load jobs error response:', errorText);
            showNotification('Failed to load jobs', 'error');
            return;
        }

        const data = await response.json();

        state.jobs.items = reset ? data.jobs : [...state.jobs.items, ...data.jobs];
        state.jobs.hasMore = data.has_more;
        state.jobs.page++;

        renderJobs();

    } catch (err) {
        console.error('Load jobs error:', err);
        showNotification('Failed to load jobs', 'error');
    } finally {
        state.jobs.loading = false;
    }
}

function renderJobs() {
    const { jobsList, jobsLoadMoreBtn } = elements;

    const bodyRows = state.jobs.items.length === 0
        ? `
            <tr><td colspan="7">
                <div class="posts-empty">
                    <svg width="64" height="64" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1">
                        <line x1="8" y1="6" x2="21" y2="6"/>
                        <line x1="8" y1="12" x2="21" y2="12"/>
                        <line x1="8" y1="18" x2="21" y2="18"/>
                        <line x1="3" y1="6" x2="3.01" y2="6"/>
                        <line x1="3" y1="12" x2="3.01" y2="12"/>
                        <line x1="3" y1="18" x2="3.01" y2="18"/>
                    </svg>
                    <p>No jobs found</p>
                </div>
            </td></tr>
        `
        : state.jobs.items.map(renderJobRow).join('');

    jobsList.innerHTML = `
        <table class="jobs-table">
            <thead>
                <tr>
                    <th class="col-thumb"></th>
                    <th class="col-id">ID</th>
                    <th class="col-title">Title</th>
                    <th class="col-status">Status ${renderThFilterBtn('status')}</th>
                    <th class="col-platform">Platform ${renderThFilterBtn('platform')}</th>
                    <th class="col-time">Added</th>
                    <th class="col-chevron"></th>
                </tr>
            </thead>
            <tbody>${bodyRows}</tbody>
        </table>
    `;
    jobsLoadMoreBtn.style.display = (state.jobs.items.length && state.jobs.hasMore) ? 'block' : 'none';
}

function renderThFilterBtn(type) {
    const active = state.jobs.filters[type] !== '';
    return `
        <button class="th-filter-btn${active ? ' active' : ''}" data-filter-type="${type}" title="Filter by ${type}">
            <svg width="12" height="12" viewBox="0 0 24 24" fill="${active ? 'currentColor' : 'none'}" stroke="currentColor" stroke-width="2" stroke-linejoin="round">
                <polygon points="22 3 2 3 10 12.46 10 19 14 21 14 12.46 22 3"/>
            </svg>
        </button>
    `;
}

function getJobsFilterOptions(type) {
    if (type === 'status') {
        return [
            ['', 'All Statuses'],
            ['pending', 'Pending'],
            ['processing', 'Processing'],
            ['completed', 'Completed'],
            ['failed', 'Failed'],
            ['canceled', 'Canceled'],
        ];
    }
    return [
        ['', 'All Platforms'],
        ...state.platformsList.map((p) => [p.name, p.display_name]),
    ];
}

function openJobsFilterPopover(btn, type) {
    // Clicking the same funnel again toggles the popover closed
    const existing = $('.jobs-filter-popover');
    if (existing && existing.dataset.filterType === type) {
        closeJobsFilterPopover();
        return;
    }
    closeJobsFilterPopover();

    const current = state.jobs.filters[type];
    const popover = document.createElement('div');
    popover.className = 'jobs-filter-popover';
    popover.dataset.filterType = type;
    popover.innerHTML = getJobsFilterOptions(type).map(([value, label]) => `
        <button class="jobs-filter-option${value === current ? ' selected' : ''}" data-value="${escapeHtml(value)}">
            ${escapeHtml(label)}
        </button>
    `).join('');

    popover.addEventListener('click', (e) => {
        const option = e.target.closest('.jobs-filter-option');
        if (!option) return;
        state.jobs.filters[type] = option.dataset.value;
        closeJobsFilterPopover();
        loadJobs(true);
    });

    document.body.appendChild(popover);
    const rect = btn.getBoundingClientRect();
    popover.style.top = `${rect.bottom + 4}px`;
    popover.style.left = `${Math.min(rect.left, window.innerWidth - popover.offsetWidth - 8)}px`;

    // Close on any click outside (deferred so the opening click doesn't trigger it)
    setTimeout(() => {
        document.addEventListener('click', handleJobsPopoverOutsideClick);
    }, 0);
}

function handleJobsPopoverOutsideClick(e) {
    if (!e.target.closest('.jobs-filter-popover')) {
        closeJobsFilterPopover();
    }
}

function closeJobsFilterPopover() {
    const popover = $('.jobs-filter-popover');
    if (popover) popover.remove();
    document.removeEventListener('click', handleJobsPopoverOutsideClick);
}

function renderJobRow(job) {
    const expanded = state.jobs.expandedIds.has(job.id);
    const post = job.post;

    const thumb = post?.thumbnail_path
        ? `<img class="job-thumb" src="/media/${post.thumbnail_path}" alt="" loading="lazy" onerror="this.style.visibility='hidden'">`
        : '<div class="job-thumb job-thumb-placeholder"></div>';
    const title = post?.title || job.share_url || job.share_text;

    return `
        <tr class="job-summary-tr${expanded ? ' expanded' : ''}" data-job-id="${job.id}">
            <td class="col-thumb">${thumb}</td>
            <td class="col-id">#${job.id}</td>
            <td class="col-title" title="${escapeHtml(title)}">${escapeHtml(title)}</td>
            <td class="col-status"><span class="job-status-badge ${job.status}">${job.status}</span></td>
            <td class="col-platform">${post ? `<span class="platform-badge">${escapeHtml(post.platform.display_name)}</span>` : ''}</td>
            <td class="col-time">${formatTime(job.created_at)}</td>
            <td class="col-chevron">
                <svg class="job-chevron" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2">
                    <polyline points="6 9 12 15 18 9"/>
                </svg>
            </td>
        </tr>
        <tr class="job-details-tr${expanded ? ' open' : ''}">
            <td class="job-row-details" colspan="7">${expanded ? renderJobDetails(job) : ''}</td>
        </tr>
    `;
}

function renderJobDetails(job) {
    const fields = `
        <div class="job-detail-field">
            <span class="job-detail-label">Share text</span>
            <div class="job-detail-value">${escapeHtml(job.share_text)}</div>
        </div>
        <div class="job-detail-field">
            <span class="job-detail-label">URL</span>
            <div class="job-detail-value"><a href="${escapeHtml(job.share_url)}" target="_blank" rel="noopener">${escapeHtml(job.share_url)}</a></div>
        </div>
        <div class="job-detail-field">
            <span class="job-detail-label">Created</span>
            <div class="job-detail-value">${new Date(job.created_at).toLocaleString()}</div>
        </div>
        <div class="job-detail-field">
            <span class="job-detail-label">Updated</span>
            <div class="job-detail-value">${new Date(job.updated_at).toLocaleString()}</div>
        </div>
    `;

    const viewBtn = (job.post_id && job.status === 'completed')
        ? `<button class="btn-secondary job-view-media-btn" data-post-id="${job.post_id}">View media</button>`
        : '';

    return fields + viewBtn + renderJobError(job.error);
}

function renderJobError(error) {
    if (!error || Object.keys(error).length === 0) return '';

    // Shape 1: {"error": "Post is non-existent"} - not a program error
    if (typeof error.error === 'string') {
        return `<div class="job-error-message">${escapeHtml(error.error)}</div>`;
    }

    // Shape 2: {"attempts": [{type, message, traceback}, ...]} - one entry per retry
    if (Array.isArray(error.attempts)) {
        const attempts = error.attempts.map((attempt, i) => `
            <details class="job-attempt">
                <summary>Attempt ${i + 1} · ${escapeHtml(attempt.type || 'Error')}</summary>
                <div class="job-attempt-body">
                    <div class="job-attempt-message">${escapeHtml(attempt.message || '')}</div>
                    ${attempt.traceback ? `<pre class="job-traceback">${escapeHtml(attempt.traceback)}</pre>` : ''}
                </div>
            </details>
        `).join('');
        return `<div class="job-attempts">${attempts}</div>`;
    }

    // Unknown shape fallback
    return `<pre class="job-traceback">${escapeHtml(JSON.stringify(error, null, 2))}</pre>`;
}

function handleJobsListClick(e) {
    const filterBtn = e.target.closest('.th-filter-btn');
    if (filterBtn) {
        openJobsFilterPopover(filterBtn, filterBtn.dataset.filterType);
        return;
    }

    const viewBtn = e.target.closest('.job-view-media-btn');
    if (viewBtn) {
        openPostModal(parseInt(viewBtn.dataset.postId));
        return;
    }

    // Only the summary row toggles - clicks in the details row
    // (e.g. selecting traceback text) never collapse it
    const summary = e.target.closest('.job-summary-tr');
    if (!summary) return;

    toggleJobRow(parseInt(summary.dataset.jobId), summary);
}

function toggleJobRow(jobId, summaryTr) {
    const detailsTr = summaryTr.nextElementSibling;
    if (state.jobs.expandedIds.has(jobId)) {
        state.jobs.expandedIds.delete(jobId);
        summaryTr.classList.remove('expanded');
        detailsTr.classList.remove('open');
    } else {
        // Only one row may be expanded at a time
        const prevExpanded = elements.jobsList.querySelector('.job-summary-tr.expanded');
        if (prevExpanded && prevExpanded !== summaryTr) {
            prevExpanded.classList.remove('expanded');
            prevExpanded.nextElementSibling.classList.remove('open');
        }
        state.jobs.expandedIds.clear();
        state.jobs.expandedIds.add(jobId);
        const job = state.jobs.items.find((j) => j.id === jobId);
        if (job) {
            detailsTr.querySelector('.job-row-details').innerHTML = renderJobDetails(job);
        }
        summaryTr.classList.add('expanded');
        detailsTr.classList.add('open');
    }
}

// ===== Delete Functionality =====
// Delete Confirmation Modal State
let pendingDelete = null; // { type: 'post' | 'item', postId, postMediaId?, details }

function initDeleteHandlers() {
    const deleteBtn = $('#modal-delete');
    const deleteConfirmModal = $('#delete-confirm-modal');
    const deleteCancelBtn = $('#delete-confirm-cancel');
    const deleteCloseBtn = $('#delete-confirm-close');

    // Delete button click
    deleteBtn?.addEventListener('click', (e) => {
        e.stopPropagation();
        showDeleteOptions();
    });

    // Cancel delete
    [deleteCancelBtn, deleteCloseBtn, deleteConfirmModal].forEach(el => {
        el?.addEventListener('click', (e) => {
            if (e.target === el) {
                hideDeleteConfirmation();
            }
        });
    });
}

function showDeleteOptions() {
    const post = state.currentPost;
    if (!post) return;

    const modal = $('#delete-confirm-modal');
    const title = $('#delete-confirm-title');
    const details = $('#delete-confirm-details');
    const actionsDiv = modal.querySelector('.delete-confirm-actions');

    const mediaCount = post.media_items?.length || 0;
    const hasThumb = post.thumbnail_path ? 1 : 0;

    if (mediaCount <= 1) {
        // Single item or no items - show simple confirmation to delete post
        title.textContent = 'Delete Post?';
        details.innerHTML = `
            <p><strong>This will delete:</strong></p>
            <ul>
                <li>Post: "${post.title || 'Untitled'}"</li>
                ${mediaCount > 0 ? `<li>1 media file</li>` : ''}
                ${hasThumb ? '<li>1 thumbnail</li>' : ''}
                <li>All associated metadata</li>
            </ul>
            <p style="margin-top: 12px; color: var(--text-secondary);">
                Physical files will be removed from disk.
            </p>
        `;

        // Simple confirm/cancel buttons
        actionsDiv.innerHTML = `
            <button class="btn-secondary" id="delete-confirm-cancel">Cancel</button>
            <button class="btn-danger" id="delete-confirm-delete-post">Delete Post</button>
        `;

        // Add click handler for delete post button
        const deletePostBtn = $('#delete-confirm-delete-post');
        deletePostBtn.addEventListener('click', async () => {
            await executeDelete({ type: 'post', postId: post.id });
            hideDeleteConfirmation();
        });

    } else {
        // Multiple items - show options to delete post or current item
        const currentIndex = state.currentMediaIndex;
        const currentItem = post.media_items?.[currentIndex];

        title.textContent = 'Delete Options';
        details.innerHTML = `
            <p><strong>What would you like to delete?</strong></p>
            <p style="margin-top: 12px; color: var(--text-secondary);">
                This post has ${mediaCount} media items. You can delete the entire post or just the current item.
            </p>
        `;

        // Two delete buttons + cancel
        actionsDiv.innerHTML = `
            <button class="btn-secondary" id="delete-confirm-cancel">Cancel</button>
            <button class="btn-danger" id="delete-confirm-delete-item" style="background: rgba(220, 38, 38, 0.7);">
                Delete Current Item (${currentIndex + 1}/${mediaCount})
            </button>
            <button class="btn-danger" id="delete-confirm-delete-post">Delete Entire Post</button>
        `;

        // Add click handlers
        const deleteItemBtn = $('#delete-confirm-delete-item');
        const deletePostBtn = $('#delete-confirm-delete-post');

        deleteItemBtn.addEventListener('click', async () => {
            await executeDelete({
                type: 'item',
                postId: post.id,
                postMediaId: currentItem.id
            });
            hideDeleteConfirmation();
        });

        deletePostBtn.addEventListener('click', async () => {
            await executeDelete({ type: 'post', postId: post.id });
            hideDeleteConfirmation();
        });
    }

    // Re-attach cancel button handler
    const cancelBtn = $('#delete-confirm-cancel');
    const closeBtn = $('#delete-confirm-close');
    [cancelBtn, closeBtn].forEach(btn => {
        btn?.addEventListener('click', hideDeleteConfirmation);
    });

    modal.classList.add('active');
}

function hideDeleteConfirmation() {
    const modal = $('#delete-confirm-modal');
    modal.classList.remove('active');
    pendingDelete = null;
}

async function executeDelete(deleteInfo) {
    const { type, postId, postMediaId } = deleteInfo;

    try {
        if (type === 'post') {
            // Delete entire post
            const response = await fetch(`/api/posts/${postId}`, {
                method: 'DELETE',
            });

            if (!response.ok) {
                throw new Error('Failed to delete post');
            }

            const result = await response.json();

            // Remove from state
            state.posts.items = state.posts.items.filter(p => p.id !== postId);

            // Close modal and refresh grid
            closeMediaModal();
            renderPosts();

            showNotification(`Post deleted (${result.files_deleted.length} files removed)`, 'info');

        } else if (type === 'item') {
            // Delete individual media item
            const response = await fetch(`/api/posts/${postId}/media/${postMediaId}`, {
                method: 'DELETE',
            });

            if (!response.ok) {
                throw new Error('Failed to delete media item');
            }

            const result = await response.json();

            if (result.remaining_count === 0) {
                // No media left - close modal and remove post from grid
                state.posts.items = state.posts.items.filter(p => p.id !== postId);
                closeMediaModal();
                renderPosts();
                showNotification('Last media item deleted. Post removed.', 'info');
            } else {
                // Re-fetch post to get updated media list
                await fetchAndShowPost(postId);
                showNotification(`Media item deleted (${result.remaining_count} remaining)`, 'info');
            }
        }

    } catch (error) {
        console.error('Delete failed:', error);
        showNotification('Failed to delete. Please try again.', 'error');
    }
}

async function fetchAndShowPost(postId) {
    try {
        const response = await fetch(`/api/posts/${postId}`);
        if (!response.ok) throw new Error('Failed to fetch post');

        const updatedPost = await response.json();

        // Update in state
        const index = state.posts.items.findIndex(p => p.id === postId);
        if (index !== -1) {
            state.posts.items[index] = updatedPost;
        }

        // Update modal view
        state.currentPost = updatedPost;
        state.currentMediaIndex = Math.min(state.currentMediaIndex, updatedPost.media_items.length - 1);

        // Re-render the media
        renderCurrentMedia();

    } catch (error) {
        console.error('Failed to refresh post:', error);
        closeMediaModal();
    }
}

// ===== Dedup =====
// One task = one pair of look-alike images. Image A is the base; B is overlaid on
// exactly the same box and revealed while Space / the mouse button is held.
const DEDUP_MAX_ZOOM = 32;

function initDedup() {
    const { dedupStage } = elements;

    dedupStage.addEventListener('mousedown', (e) => {
        if (e.button !== 0) return;
        e.preventDefault(); // No image dragging or text selection
        // Zoomed in, the mouse pans (Space still reveals B); otherwise holding it reveals B
        if (state.dedup.zoom.scale > 1) {
            state.dedup.dragFrom = { x: e.clientX, y: e.clientY };
            renderDedupStage();
        } else {
            setDedupReveal(true);
        }
    });
    // On document, so a drag continues when the cursor leaves the stage
    document.addEventListener('mousemove', handleDedupDrag);
    document.addEventListener('mouseup', () => {
        // A drag may overlap with holding Space, which must keep revealing B
        if (state.dedup.dragFrom) endDedupDrag();
        else setDedupReveal(false);
    });
    dedupStage.addEventListener('wheel', handleDedupWheel, { passive: false });
    window.addEventListener('blur', () => {
        endDedupDrag();
        setDedupReveal(false);
    });

    elements.dedupMergeBtn.addEventListener('click', () => resolveDedupTask('merge'));
    elements.dedupDistinctBtn.addEventListener('click', () => resolveDedupTask('distinct'));
    elements.dedupSkipBtn.addEventListener('click', skipDedupTask);
    elements.dedupUndoBtn.addEventListener('click', undoDedupDecision);
    elements.dedupCards.addEventListener('click', handleDedupCardsClick);
    elements.dedupEmpty.addEventListener('click', (e) => {
        if (!e.target.closest('#dedup-revisit-btn')) return;
        state.dedup.skipped = [];
        if (state.dedup.lastDecision?.action === 'skip') setLastDedupDecision(null);
        loadNextDedupTask();
    });

    document.addEventListener('keydown', handleDedupKeyDown);
    document.addEventListener('keyup', handleDedupKeyUp);

    // Merges and not-duplicates are remembered by the server, so undo survives a reload
    refreshDedupBadge().then((stats) => {
        if (stats && !state.dedup.lastDecision) setLastDedupDecision(stats.last_decision);
    });
}

function dedupKeysActive(e) {
    if (state.currentPage !== 'dedup') return false;
    if ($('.modal-overlay.active')) return false;
    if (e.metaKey || e.ctrlKey || e.altKey) return false;
    return !['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName);
}

function handleDedupKeyDown(e) {
    if (!dedupKeysActive(e)) return;
    const key = e.key.toLowerCase();
    if (e.repeat) {
        if (key === ' ') e.preventDefault();
        return;
    }

    // Undo also works once no tasks are left
    if (key === 'z') {
        e.preventDefault();
        undoDedupDecision();
        return;
    }

    const { candidate } = state.dedup;
    if (!candidate) return;
    switch (key) {
        case ' ': setDedupReveal(true); break;
        case 't': state.dedup.revealLatched = !state.dedup.revealLatched; renderDedupStage(); break;
        case 'd': state.dedup.difference = !state.dedup.difference; renderDedupStage(); break;
        case '0': resetDedupZoom(); renderDedupStage(); break;
        case '1': case 'arrowleft': selectDedupKeeper(candidate.asset_a.id); break;
        case '2': case 'arrowright': selectDedupKeeper(candidate.asset_b.id); break;
        case 'enter': resolveDedupTask('merge'); break;
        case 'n': resolveDedupTask('distinct'); break;
        case 's': skipDedupTask(); break;
        default: return;
    }
    // Also stops a focused button from being activated by Space/Enter
    e.preventDefault();
}

function handleDedupKeyUp(e) {
    if (e.key !== ' ' || state.currentPage !== 'dedup') return;
    e.preventDefault();
    setDedupReveal(false);
}

function setDedupReveal(held) {
    if (state.dedup.revealHeld === held) return;
    state.dedup.revealHeld = held;
    renderDedupStage();
}

function resetDedupZoom() {
    state.dedup.zoom = { scale: 1, x: 0, y: 0 };
}

function handleDedupWheel(e) {
    if (!state.dedup.candidate) return;
    e.preventDefault();
    const rect = elements.dedupStage.getBoundingClientRect();
    const zoom = state.dedup.zoom;
    const cursorX = e.clientX - rect.left;
    const cursorY = e.clientY - rect.top;

    const scale = Math.min(DEDUP_MAX_ZOOM, Math.max(1, zoom.scale * Math.exp(-e.deltaY * 0.002)));
    const ratio = scale / zoom.scale;
    zoom.scale = scale;
    // Keep the point under the cursor fixed
    panDedupTo(cursorX - (cursorX - zoom.x) * ratio, cursorY - (cursorY - zoom.y) * ratio);
}

function panDedupTo(x, y) {
    const { zoom } = state.dedup;
    // Never pan past the image box edges
    const clamp = (value, size) => Math.min(0, Math.max(size * (1 - zoom.scale), value));
    zoom.x = clamp(x, elements.dedupStage.clientWidth);
    zoom.y = clamp(y, elements.dedupStage.clientHeight);
    renderDedupStage();
}

function handleDedupDrag(e) {
    const { dragFrom, zoom } = state.dedup;
    if (!dragFrom) return;
    state.dedup.dragFrom = { x: e.clientX, y: e.clientY };
    panDedupTo(zoom.x + e.clientX - dragFrom.x, zoom.y + e.clientY - dragFrom.y);
}

function endDedupDrag() {
    if (!state.dedup.dragFrom) return;
    state.dedup.dragFrom = null;
    renderDedupStage();
}

function renderDedupStage() {
    const { candidate, keepId, revealHeld, revealLatched, difference, zoom } = state.dedup;
    if (!candidate) return;

    const showB = revealHeld !== revealLatched;
    const overlay = elements.dedupLayers.querySelector('.dedup-img-b');
    overlay?.classList.toggle('visible', showB || difference);
    overlay?.classList.toggle('difference', difference);

    elements.dedupLayers.style.transform = `translate(${zoom.x}px, ${zoom.y}px) scale(${zoom.scale})`;
    elements.dedupLayers.classList.toggle('pixelated', zoom.scale >= 4);
    elements.dedupStage.classList.toggle('zoomed', zoom.scale > 1);
    elements.dedupStage.classList.toggle('dragging', state.dedup.dragFrom !== null);

    const shown = showB ? candidate.asset_b : candidate.asset_a;
    let label = difference ? 'Difference A − B' : `${showB ? 'B' : 'A'}${shown.id === keepId ? ' · keep' : ''}`;
    if (revealLatched && !difference) label += ' (flipped)';
    if (zoom.scale > 1) label += ` · ${zoom.scale.toFixed(1)}×`;
    elements.dedupStageLabel.textContent = label;
    elements.dedupStageLabel.classList.toggle('is-b', showB && !difference);
}

function formatBytes(bytes) {
    if (bytes == null) return '?';
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / 1024 / 1024).toFixed(2)} MB`;
}

function renderDedupCard(label, asset, isKeeper) {
    const posts = asset.posts.map((ref) => {
        const where = ref.is_thumbnail ? 'thumbnail' : `#${ref.position + 1}`;
        return `
            <li>
                <button class="dedup-post-link" data-post-id="${ref.post_id}" title="Open post">
                    <span class="dedup-post-platform">${escapeHtml(ref.platform)}</span>
                    <span class="dedup-post-title">${escapeHtml(ref.title || 'Untitled')}</span>
                    <span class="dedup-post-where">${where}</span>
                </button>
            </li>
        `;
    }).join('');

    return `
        <div class="dedup-card ${isKeeper ? 'keep' : ''}" data-asset-id="${asset.id}">
            <div class="dedup-card-header">
                <span class="dedup-card-label">${label}</span>
                <span class="dedup-keep-tag">${isKeeper ? 'Keep' : 'Remove'}</span>
            </div>
            <div class="dedup-card-meta">
                <span>${asset.width ?? '?'} × ${asset.height ?? '?'}</span>
                <span>${formatBytes(asset.file_size)}</span>
                <span>${escapeHtml(asset.file_format || '?')}</span>
                <span>${escapeHtml(asset.media_type)}</span>
            </div>
            <ul class="dedup-posts">${posts || '<li class="muted">Not used by any post</li>'}</ul>
        </div>
    `;
}

function renderDedupCards() {
    const { candidate, keepId } = state.dedup;
    elements.dedupCards.innerHTML =
        renderDedupCard('A', candidate.asset_a, candidate.asset_a.id === keepId) +
        renderDedupCard('B', candidate.asset_b, candidate.asset_b.id === keepId) +
        `<div class="dedup-distance">Hash distance ${candidate.distance} / 64</div>`;
    const keepLabel = keepId === candidate.asset_a.id ? 'A' : 'B';
    elements.dedupMergeBtn.textContent = `Duplicate — keep ${keepLabel}`;
}

function handleDedupCardsClick(e) {
    const postLink = e.target.closest('[data-post-id]');
    if (postLink) {
        openPostModal(Number(postLink.dataset.postId));
        return;
    }
    const card = e.target.closest('.dedup-card');
    if (card) selectDedupKeeper(Number(card.dataset.assetId));
}

function selectDedupKeeper(assetId) {
    state.dedup.keepId = assetId;
    renderDedupCards();
    renderDedupStage();
}

async function loadDedupImage(asset) {
    const img = new Image();
    img.draggable = false;
    img.alt = '';
    img.src = `/media/${asset.file_path}`;
    try {
        await img.decode();
    } catch {
        // Broken file: still shown (as broken) so the user can decide
    }
    return img;
}

/** Show the next task; `preferId` is shown first if it is still pending. A newer call supersedes a running one. */
async function loadNextDedupTask(preferId = null) {
    const dedup = state.dedup;
    const loadId = ++dedup.loadId;
    dedup.loading = true;
    elements.dedupTask.classList.add('loading');

    try {
        const params = new URLSearchParams();
        if (dedup.skipped.length) params.set('exclude', dedup.skipped.join(','));
        if (preferId) params.set('prefer', preferId);
        const response = await fetch(`/api/dedup/next?${params}`);
        if (!response.ok) throw new Error(`HTTP ${response.status}`);

        if (response.status === 204) {
            if (loadId === dedup.loadId) showDedupEmpty();
        } else {
            const candidate = await response.json();
            // Decode both before showing, so the very first flip is instant
            const [imgA, imgB] = await Promise.all([loadDedupImage(candidate.asset_a), loadDedupImage(candidate.asset_b)]);
            if (loadId === dedup.loadId) showDedupTask(candidate, imgA, imgB);
        }
    } catch (err) {
        if (loadId !== dedup.loadId) return;
        console.error('Load dedup task error:', err);
        showNotification('Failed to load dedup task', 'error');
    } finally {
        if (loadId === dedup.loadId) {
            dedup.loading = false;
            elements.dedupTask.classList.remove('loading');
        }
    }
    refreshDedupBadge();
}

function showDedupTask(candidate, imgA, imgB) {
    Object.assign(state.dedup, {
        candidate,
        keepId: candidate.suggested_keep_id,
        revealHeld: false,
        revealLatched: false,
        difference: false,
        dragFrom: null,
    });
    resetDedupZoom();

    imgA.className = 'dedup-img dedup-img-a';
    imgB.className = 'dedup-img dedup-img-b';
    elements.dedupLayers.replaceChildren(imgA, imgB);

    let warning = '';
    if (!imgA.naturalWidth || !imgB.naturalWidth) {
        warning = `Image ${!imgA.naturalWidth ? 'A' : 'B'} failed to load`;
    } else {
        const ratioA = imgA.naturalWidth / imgA.naturalHeight;
        const ratioB = imgB.naturalWidth / imgB.naturalHeight;
        if (Math.abs(ratioA - ratioB) / Math.max(ratioA, ratioB) > 0.01) {
            warning = `Aspect ratios differ (${ratioA.toFixed(3)} vs ${ratioB.toFixed(3)}): the images cannot line up exactly`;
        }
    }
    elements.dedupWarning.textContent = warning;
    elements.dedupWarning.style.display = warning ? 'block' : 'none';

    elements.dedupEmpty.style.display = 'none';
    elements.dedupTask.style.display = 'flex';
    renderDedupCards();
    renderDedupStage();
}

function showDedupEmpty() {
    state.dedup.candidate = null;
    elements.dedupLayers.replaceChildren();
    elements.dedupTask.style.display = 'none';

    const skipped = state.dedup.skipped.length;
    elements.dedupEmpty.innerHTML = skipped
        ? `<p>No more tasks for now</p>
           <p class="muted">You skipped ${skipped} task${skipped === 1 ? '' : 's'}.</p>
           <button class="btn-secondary" id="dedup-revisit-btn">Revisit skipped</button>`
        : `<p>All caught up</p>
           <p class="muted">New look-alike images are queued here as they are downloaded.</p>`;
    elements.dedupEmpty.style.display = 'flex';
}

function skipDedupTask() {
    const { candidate, saving, loading } = state.dedup;
    if (saving || loading || !candidate) return;
    state.dedup.skipped.push(candidate.id);
    setLastDedupDecision({ action: 'skip', candidate_id: candidate.id });
    loadNextDedupTask();
}

function setLastDedupDecision(decision) {
    state.dedup.lastDecision = decision;
    elements.dedupNotice.style.display = decision ? 'flex' : 'none';
    if (!decision) return;
    const kept = decision.kept_width ? `the ${decision.kept_width} × ${decision.kept_height} image` : 'one image';
    elements.dedupNoticeText.textContent = {
        merge: `Merged. Kept ${kept}.`,
        distinct: 'Marked as not duplicate.',
        skip: 'Skipped.',
    }[decision.action];
}

/** Undo the last decision (only that one) and go back to its pair. */
async function undoDedupDecision() {
    const dedup = state.dedup;
    const decision = dedup.lastDecision;
    // Allowed while the next pair is still loading: that is when a misclick is noticed
    if (dedup.saving || !decision) return;

    if (decision.action === 'skip') {
        dedup.skipped = dedup.skipped.filter((id) => id !== decision.candidate_id);
        setLastDedupDecision(null);
        loadNextDedupTask(decision.candidate_id);
        return;
    }

    dedup.saving = true;
    let reopenedId = null;
    try {
        const response = await fetch('/api/dedup/undo', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ candidate_id: decision.candidate_id }),
        });
        const result = await response.json();
        if (response.status === 409) {
            setLastDedupDecision(null);
            showNotification(result.detail, 'error');
            return;
        }
        if (!response.ok) throw new Error(`HTTP ${response.status}`);

        reopenedId = result.reopened_id;
        setLastDedupDecision(null);
        if (decision.action === 'merge' && reopenedId === null) {
            showNotification('Undone. The other image was removed because no post uses it anymore');
        } else if (result.missing) {
            showNotification(`Undone, except for ${result.missing} link${result.missing === 1 ? '' : 's'} to posts deleted since`);
        }
    } catch (err) {
        console.error('Undo dedup decision error:', err);
        showNotification('Failed to undo', 'error');
        return;
    } finally {
        dedup.saving = false;
    }
    if (decision.action === 'merge') forgetLoadedPosts();
    loadNextDedupTask(reopenedId);
}

/** File paths changed on the server: cached library/job lists may point at files that moved. */
function forgetLoadedPosts() {
    state.posts.items = [];
    state.jobs.items = [];
}

async function resolveDedupTask(action) {
    const dedup = state.dedup;
    if (dedup.saving || dedup.loading || !dedup.candidate) return;
    dedup.saving = true;

    try {
        const response = await fetch(`/api/dedup/${dedup.candidate.id}/resolve`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ action, keep_asset_id: action === 'merge' ? dedup.keepId : null }),
        });
        if (response.status === 409) {
            showNotification('That task was already resolved');
        } else if (!response.ok) {
            throw new Error(`HTTP ${response.status}: ${await response.text()}`);
        } else {
            const stats = await response.json();
            updateDedupBadge(stats.pending);
            setLastDedupDecision(stats.last_decision);
        }
    } catch (err) {
        console.error('Resolve dedup task error:', err);
        showNotification('Failed to resolve task', 'error');
        return;
    } finally {
        dedup.saving = false;
    }

    if (action === 'merge') forgetLoadedPosts();
    loadNextDedupTask();
}

async function refreshDedupBadge() {
    try {
        const response = await fetch('/api/dedup/stats');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const stats = await response.json();
        updateDedupBadge(stats.pending);
        return stats;
    } catch (err) {
        console.error('Dedup stats error:', err);
        return null;
    }
}

function updateDedupBadge(pending) {
    elements.dedupBadge.textContent = pending > 99 ? '99+' : String(pending);
    elements.dedupBadge.style.display = pending > 0 ? 'flex' : 'none';
    elements.dedupRemaining.textContent = pending > 0 ? `${pending} remaining` : '';
}

// ===== Modals =====
function initModals() {
    // Media modal - close on background click
    elements.modalClose.addEventListener('click', closeMediaModal);
    
    // Close when clicking on the modal overlay or modal content background
    // but not on interactive elements inside
    const mediaModalContent = elements.mediaModal.querySelector('.media-modal-content');
    mediaModalContent.addEventListener('click', (e) => {
        // Close if clicking directly on the modal content background (not on children like media, buttons, info)
        if (e.target === mediaModalContent) {
            closeMediaModal();
        }
    });
    elements.mediaModal.addEventListener('click', (e) => {
        if (e.target === elements.mediaModal) closeMediaModal();
    });
    
    elements.mediaPrev.addEventListener('click', (e) => {
        e.stopPropagation();
        navigateMedia(-1);
    });
    elements.mediaNext.addEventListener('click', (e) => {
        e.stopPropagation();
        navigateMedia(1);
    });
    
    // Keyboard navigation
    document.addEventListener('keydown', (e) => {
        if (!elements.mediaModal.classList.contains('active')) return;
        
        if (e.key === 'Escape') closeMediaModal();
        if (e.key === 'ArrowLeft') navigateMedia(-1);
        if (e.key === 'ArrowRight') navigateMedia(1);
    });
    
    // Settings modal
    elements.settingsBtn.addEventListener('click', (e) => {
        e.preventDefault();
        openSettingsModal();
    });
    elements.settingsClose.addEventListener('click', closeSettingsModal);
    elements.settingsModal.addEventListener('click', (e) => {
        if (e.target === elements.settingsModal) closeSettingsModal();
    });
    document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && elements.settingsModal.classList.contains('active')) closeSettingsModal();
    });
    elements.dedupThreshold.addEventListener('input', (e) => {
        elements.dedupThresholdValue.textContent = e.target.value;
    });
    elements.dedupThreshold.addEventListener('change', async (e) => {
        if (!await saveSetting({ dedup_threshold: Number(e.target.value) })) return;
        refreshDedupBadge();
        if (state.currentPage === 'dedup') loadNextDedupTask(state.dedup.candidate?.id);
    });
}

async function openPostModal(postId) {
    try {
        const response = await fetch(`/api/posts/${postId}`);
        
        if (!response.ok) {
            const errorText = await response.text();
            console.error('Open post modal error response:', response.status, errorText);
            throw new Error(`Post not found (${response.status})`);
        }
        
        const post = await response.json();
        state.currentPost = post;
        state.currentMediaIndex = 0;
        
        // Update modal info
        elements.creatorName.textContent = post.creator.display_name || post.creator.username || 'Unknown';
        elements.postTitle.textContent = post.title || '';
        
        if (post.creator.profile_pic_path) {
            elements.creatorAvatar.src = `/media/${post.creator.profile_pic_path}`;
            elements.creatorAvatar.style.display = 'block';
        } else {
            elements.creatorAvatar.style.display = 'none';
        }
        
        // Show navigation if multiple displayable media items
        const displayableItems = getDisplayableMediaItems(post.media_items);
        if (displayableItems.length > 1) {
            elements.mediaNav.style.display = 'flex';
        } else {
            elements.mediaNav.style.display = 'none';
        }

        renderCurrentMedia();
        elements.mediaModal.classList.add('active');
        document.body.style.overflow = 'hidden';
        
    } catch (err) {
        console.error('Open post modal error:', err);
        showNotification('Failed to load post', 'error');
    }
}

/**
 * Process media items into displayable items.
 * Merges live_photo and live_video (same position) into a single displayable item.
 */
function getDisplayableMediaItems(mediaItems) {
    if (!mediaItems) return [];

    const displayable = [];
    const liveVideosByPosition = new Map();

    // First pass: collect live_video items by position
    for (const item of mediaItems) {
        if (item.media_type === 'live_video') {
            liveVideosByPosition.set(item.position, item);
        }
    }

    // Second pass: create displayable items (skip live_video, merge with live_photo)
    for (const item of mediaItems) {
        if (item.media_type === 'live_video') {
            continue; // Skip, will be merged with live_photo
        }

        if (item.media_type === 'live_photo') {
            // Merge with corresponding live_video
            displayable.push({
                ...item,
                liveVideo: liveVideosByPosition.get(item.position) || null
            });
        } else {
            displayable.push(item);
        }
    }

    return displayable;
}

function renderCurrentMedia() {
    const post = state.currentPost;
    if (!post || !post.media_items || post.media_items.length === 0) {
        elements.mediaViewer.innerHTML = '<p style="color: var(--text-muted);">No media available</p>';
        return;
    }

    const displayableItems = getDisplayableMediaItems(post.media_items);
    const mediaItem = displayableItems[state.currentMediaIndex];
    if (!mediaItem || !mediaItem.file_path) {
        elements.mediaViewer.innerHTML = '<p style="color: var(--text-muted);">Media not found</p>';
        return;
    }

    const mediaPath = `/media/${mediaItem.file_path}`;

    if (mediaItem.media_type === 'video') {
        elements.mediaViewer.innerHTML = `
            <video src="${mediaPath}" controls autoplay playsinline></video>
        `;
    } else if (mediaItem.media_type === 'live_photo' && mediaItem.liveVideo) {
        // Live photo with video component
        const videoPath = `/media/${mediaItem.liveVideo.file_path}`;
        elements.mediaViewer.innerHTML = `
            <div class="live-photo-container">
                <img class="live-photo-image" src="${mediaPath}" alt="${escapeHtml(post.title || 'Media')}">
                <video class="live-photo-video" src="${videoPath}" loop playsinline></video>
                <div class="live-photo-icon">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor">
                        <circle cx="12" cy="12" r="10" fill="none" stroke="currentColor" stroke-width="2"/>
                        <circle cx="12" cy="12" r="4"/>
                    </svg>
                </div>
            </div>
        `;
        // Add hover event listeners for live photo
        initLivePhotoHover();
    } else {
        elements.mediaViewer.innerHTML = `
            <img src="${mediaPath}" alt="${escapeHtml(post.title || 'Media')}">
        `;
    }

    // Update counter
    elements.mediaCounter.textContent = `${state.currentMediaIndex + 1} / ${displayableItems.length}`;

    // Update nav buttons
    elements.mediaPrev.disabled = state.currentMediaIndex === 0;
    elements.mediaNext.disabled = state.currentMediaIndex === displayableItems.length - 1;
}

/**
 * Initialize hover interaction for live photos.
 * On icon hover, show and play the video; on mouse leave, show the image.
 */
function initLivePhotoHover() {
    const container = elements.mediaViewer.querySelector('.live-photo-container');
    if (!container) return;

    const icon = container.querySelector('.live-photo-icon');
    const video = container.querySelector('.live-photo-video');
    const image = container.querySelector('.live-photo-image');

    if (!icon || !video || !image) return;

    icon.addEventListener('mouseenter', () => {
        container.classList.add('playing');
        video.currentTime = 0;
        video.play().catch(() => {});
    });

    icon.addEventListener('mouseleave', () => {
        container.classList.remove('playing');
        video.pause();
    });
}

function navigateMedia(direction) {
    if (!state.currentPost) return;

    const displayableItems = getDisplayableMediaItems(state.currentPost.media_items);
    const newIndex = state.currentMediaIndex + direction;
    if (newIndex < 0 || newIndex >= displayableItems.length) return;

    state.currentMediaIndex = newIndex;
    renderCurrentMedia();
}

function closeMediaModal() {
    elements.mediaModal.classList.remove('active');
    document.body.style.overflow = '';
    
    // Pause any playing video
    const video = elements.mediaViewer.querySelector('video');
    if (video) video.pause();
    
    state.currentPost = null;
}

function openSettingsModal() {
    elements.settingsModal.classList.add('active');
    document.body.style.overflow = 'hidden';
    loadSettings();
}

/** Show what is saved on the server. The control stays disabled until that is known. */
async function loadSettings() {
    elements.dedupThreshold.disabled = true;
    try {
        const response = await fetch('/api/settings');
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const settings = await response.json();
        elements.dedupThreshold.max = Math.max(20, settings.dedup_threshold);
        elements.dedupThreshold.value = settings.dedup_threshold;
        elements.dedupThresholdValue.textContent = settings.dedup_threshold;
        elements.dedupThreshold.disabled = false;
    } catch (err) {
        console.error('Load settings error:', err);
        showNotification('Failed to load settings', 'error');
    }
}

async function saveSetting(change) {
    try {
        const response = await fetch('/api/settings', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(change),
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return true;
    } catch (err) {
        console.error('Save setting error:', err);
        showNotification('Failed to save setting', 'error');
        loadSettings(); // Back to what is actually saved
        return false;
    }
}

function closeSettingsModal() {
    elements.settingsModal.classList.remove('active');
    document.body.style.overflow = '';
}

// ===== Thumbnail Preview =====
function showThumbnailPreview(path, e) {
    const preview = elements.thumbnailPreview;
    preview.querySelector('img').src = `/media/${path}`;
    preview.classList.add('visible');
    moveThumbnailPreview(e);
}

function moveThumbnailPreview(e) {
    const preview = elements.thumbnailPreview;
    const previewHeight = 220;
    const previewWidth = 180;
    const margin = 20;
    const viewportWidth = window.innerWidth;

    let x = e.clientX;
    let y;
    let transformY;
    
    // Check if thumbnail would go above viewport when positioned above cursor
    if (e.clientY - margin - previewHeight < 0) {
        // Position below cursor
        y = e.clientY + margin;
        transformY = '0%';
    } else {
        // Position above cursor (default)
        y = e.clientY - margin;
        transformY = '-100%';
    }
    
    // Check horizontal bounds
    let transformX = '-50%';
    if (x - previewWidth / 2 < 0) {
        x = margin;
        transformX = '0%';
    } else if (x + previewWidth / 2 > viewportWidth) {
        x = viewportWidth - margin;
        transformX = '-100%';
    }
    
    preview.style.left = x + 'px';
    preview.style.top = y + 'px';
    preview.style.transform = `translate(${transformX}, ${transformY})`;
}

function hideThumbnailPreview() {
    elements.thumbnailPreview.classList.remove('visible');
}

// ===== Storage =====
function saveTasksToStorage() {
    // Only keep last 50 tasks
    const tasksToSave = state.tasks; //.slice(0, 50);

    localStorage.setItem('tasks', JSON.stringify(tasksToSave));
}

function loadTasksFromStorage() {
    try {
        const saved = localStorage.getItem('tasks');
        if (saved) {
            state.tasks = JSON.parse(saved);
            renderTasks();
            updateTaskCount();

            state.tasks.forEach((task) => {
                if (task.status === 'pending' || task.status === 'processing') {
                    // Resume polling for active tasks
                    startPolling(task.id);
                } else if (task.status === 'completed' && task.postId && !task.thumbnailPath) {
                    // Fetch missing thumbnail for completed tasks
                    fetchPostDetails(task.id, task.postId);
                }
            });
        }
    } catch (err) {
        console.error('Load tasks error:', err);
    }
}

// ===== Utilities =====
function escapeHtml(str) {
    if (!str) return '';
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
}

function formatTime(isoString) {
    const date = new Date(isoString);
    const now = new Date();
    const diff = now - date;
    
    if (diff < 60000) return 'Just now';
    if (diff < 3600000) return `${Math.floor(diff / 60000)}m ago`;
    if (diff < 86400000) return `${Math.floor(diff / 3600000)}h ago`;
    if (diff < 604800000) return `${Math.floor(diff / 86400000)}d ago`;
    
    return date.toLocaleDateString();
}

function showNotification(message, type = 'info') {
    // Simple notification - could be enhanced with a toast library
    console.log(`[${type.toUpperCase()}]`, message);
    
    // Create a simple toast
    const toast = document.createElement('div');
    toast.style.cssText = `
        position: fixed;
        bottom: 24px;
        left: 50%;
        transform: translateX(-50%);
        background: ${type === 'error' ? 'var(--error)' : 'var(--bg-elevated)'};
        color: ${type === 'error' ? 'white' : 'var(--text-primary)'};
        padding: 12px 24px;
        border-radius: var(--radius-md);
        font-size: 0.9rem;
        z-index: 2000;
        box-shadow: 0 8px 24px rgba(0, 0, 0, 0.3);
        animation: fadeIn 0.2s ease;
    `;
    toast.textContent = message;
    document.body.appendChild(toast);
    
    setTimeout(() => {
        toast.style.opacity = '0';
        toast.style.transition = 'opacity 0.2s ease';
        setTimeout(() => toast.remove(), 200);
    }, 3000);
}
