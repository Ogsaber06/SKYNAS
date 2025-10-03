// Helper functions
function getCurrentDir() {
    const breadcrumb = document.querySelector('.breadcrumb');
    return breadcrumb ? breadcrumb.dataset.currentDir || '' : '';
}

function showToast(message, type = 'success') {
    const toast = document.createElement('div');
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    document.body.appendChild(toast);
    
    setTimeout(() => {
        toast.classList.add('show');
        setTimeout(() => {
            toast.classList.remove('show');
            setTimeout(() => toast.remove(), 300);
        }, 3000);
    }, 100);
}

// File management functions
function initFileManagement() {
    // Upload functionality
    const uploadBtn = document.getElementById('uploadBtn');
    const fileInput = document.getElementById('fileInput');
    
    if (uploadBtn && fileInput) {
        uploadBtn.addEventListener('click', function() {
            fileInput.value = '';
            fileInput.click();
        });

        fileInput.addEventListener('change', function() {
            if (this.files.length > 0) {
                uploadFiles(this.files);
            }
        });
    }

    // Folder creation
    const createFolderBtn = document.getElementById('createFolderBtn');
    const folderForm = document.getElementById('folderForm');
    
    if (createFolderBtn && folderForm) {
        createFolderBtn.addEventListener('click', function() {
            document.getElementById('folderName').value = '';
            document.getElementById('folderModal').style.display = 'block';
        });

        folderForm.addEventListener('submit', function(e) {
            e.preventDefault();
            createFolder();
        });
    }

    // Modal close handlers
    document.querySelectorAll('.modal .close').forEach(btn => {
        btn.addEventListener('click', function() {
            this.closest('.modal').style.display = 'none';
        });
    });
}

let activeXHR = null;

function uploadFiles(files) {
    const uploadModal = document.getElementById('uploadModal');
    const progressContainer = document.getElementById('uploadProgressContainer');
    const cancelBtn = document.getElementById('cancelUploadBtn');
    
    // Clear previous progress
    progressContainer.innerHTML = '';
    
    // Add progress bars for each file
    Array.from(files).forEach((file, index) => {
        const progressDiv = document.createElement('div');
        progressDiv.className = 'upload-progress';
        progressDiv.innerHTML = `
            <h4>${file.name}</h4>
            <div class="progress-container">
                <div class="progress-bar" id="progress-${index}"></div>
            </div>
            <div class="progress-info">
                <span id="percentage-${index}">0%</span>
                <span id="status-${index}">Waiting</span>
            </div>
        `;
        progressContainer.appendChild(progressDiv);
    });

    // Show modal
    uploadModal.style.display = 'block';
    
    // Reset cancel button
    cancelBtn.onclick = null;
    cancelBtn.textContent = 'Cancel Upload';
    cancelBtn.disabled = false;

    // Prepare form data
    const formData = new FormData();
    formData.append('current_dir', getCurrentDir());
    Array.from(files).forEach(file => {
        formData.append('files', file);
    });

    // Make the request
    const xhr = new XMLHttpRequest();
    activeXHR = xhr;
    
    xhr.open('POST', '/upload', true);

    xhr.upload.onprogress = function(e) {
        if (e.lengthComputable) {
            const percentComplete = Math.round((e.loaded / e.total) * 100);
            document.querySelectorAll('.progress-bar').forEach(bar => {
                bar.style.width = percentComplete + '%';
            });
            document.querySelectorAll('[id^="percentage-"]').forEach(el => {
                el.textContent = percentComplete + '%';
            });
            document.querySelectorAll('[id^="status-"]').forEach(el => {
                el.textContent = 'Uploading...';
            });
        }
    };

    xhr.onload = function() {
        activeXHR = null;
        if (xhr.status === 200) {
            document.querySelectorAll('[id^="status-"]').forEach(el => {
                el.textContent = 'Upload complete';
            });
            setTimeout(() => {
                uploadModal.style.display = 'none';
                window.location.reload();
            }, 1000);
        } else {
            showToast('Upload failed: ' + xhr.statusText, 'error');
            uploadModal.style.display = 'none';
        }
    };

    xhr.onerror = function() {
        activeXHR = null;
        showToast('Upload failed. Please try again.', 'error');
        uploadModal.style.display = 'none';
    };
    
    xhr.onabort = function() {
        showToast('Upload cancelled', 'warning');
        uploadModal.style.display = 'none';
    };

    // Set up cancel button
    cancelBtn.onclick = function() {
        if (activeXHR) {
            activeXHR.abort();
            activeXHR = null;
            this.disabled = true;
            this.textContent = 'Cancelling...';
        }
    };

    xhr.send(formData);
}

function createFolder() {
    const folderName = document.getElementById('folderName').value.trim();
    const currentDir = getCurrentDir();
    const folderModal = document.getElementById('folderModal');

    if (!folderName) {
        showToast('Folder name is required', 'error');
        return;
    }

    // Validate folder name
    if (/[\\/:*?"<>|]/.test(folderName)) {
        showToast('Folder name contains invalid characters', 'error');
        return;
    }

    fetch('/create_folder', {
        method: 'POST',
        headers: {
            'Content-Type': 'application/x-www-form-urlencoded',
        },
        body: `folder_name=${encodeURIComponent(folderName)}&current_dir=${encodeURIComponent(currentDir)}`
    })
    .then(response => response.json())
    .then(data => {
        if (data.success) {
            showToast('Folder created successfully');
            folderModal.style.display = 'none';
            window.location.reload();
        } else {
            throw new Error(data.error || 'Failed to create folder');
        }
    })
    .catch(error => {
        showToast('Error: ' + error.message, 'error');
    });
}

// Main initialization
document.addEventListener('DOMContentLoaded', function() {
    // Initialize file management first
    initFileManagement();
    
    // Initialize checkboxes and selection
    const selectAllCheckbox = document.getElementById('selectAll');
    const fileCheckboxes = document.querySelectorAll('.file-checkbox');
    const actionButtons = document.querySelectorAll('.action-buttons button');
    const fileItems = document.querySelectorAll('.file-list-item');
    
    const isSuperuserView = document.querySelector('.superuser-view-notice') !== null;
    
    // Toggle action buttons based on selection
    function toggleActionButtons() {
        const selectedCount = document.querySelectorAll('.file-checkbox:checked').length;
        const isSingleSelected = selectedCount === 1;
        
        actionButtons.forEach(button => {
            if (button.id !== 'createFolderBtn' && button.id !== 'uploadBtn') {
                button.disabled = selectedCount === 0;
                
                // Rename only works for single selection
                if (button.id === 'renameBtn') {
                    button.disabled = !isSingleSelected;
                }
            }
        });
    }
    
    // Select all/none
    if (selectAllCheckbox) {
        selectAllCheckbox.addEventListener('change', function() {
            const isChecked = this.checked;
            fileCheckboxes.forEach(checkbox => {
                checkbox.checked = isChecked;
            });
            toggleActionButtons();
        });
    }
    
    // Individual checkbox changes
    fileCheckboxes.forEach(checkbox => {
        checkbox.addEventListener('change', function() {
            if (!this.checked && selectAllCheckbox) {
                selectAllCheckbox.checked = false;
            }
            toggleActionButtons();
        });
    });
    
    // Initialize buttons
    toggleActionButtons();

    // Other initializations
    if (document.getElementById('loginChart')) {
        initLoginChart();
    }
    
    if (document.querySelector('.folder-tree') && !isSuperuserView) {
        initFolderTree();
    }
    
    if (!isSuperuserView) {
        initFileItemHandlers();
    } else {
        initSuperuserDownloadHandlers();
    }
    
    initSearchHandlers();
});

// Add this to handle file categories
function filterFilesByCategory(category) {
    const fileItems = document.querySelectorAll('.file-list-item');
    
    fileItems.forEach(item => {
        if (item.classList.contains('folder-item')) {
            item.style.display = category === 'all' ? 'flex' : 'none';
            return;
        }
        
        const fileName = item.dataset.name.toLowerCase();
        let showItem = false;
        
        switch(category) {
            case 'all':
                showItem = true;
                break;
            case 'documents':
                showItem = ['.pdf','.doc','.docx','.txt','.xls','.xlsx','.ppt','.pptx']
                    .some(ext => fileName.endsWith(ext));
                break;
            case 'images':
                showItem = ['.jpg','.jpeg','.png','.gif','.bmp','.svg','.webp']
                    .some(ext => fileName.endsWith(ext));
                break;
            case 'videos':
                showItem = ['.mp4','.mov','.avi','.mkv','.webm','.flv']
                    .some(ext => fileName.endsWith(ext));
                break;
            case 'audio':
                showItem = ['.mp3','.wav','.ogg','.m4a','.flac']
                    .some(ext => fileName.endsWith(ext));
                break;
            case 'other':
                showItem = ![].concat(
                    ['.pdf','.doc','.docx','.txt','.xls','.xlsx','.ppt','.pptx'],
                    ['.jpg','.jpeg','.png','.gif','.bmp','.svg','.webp'],
                    ['.mp4','.mov','.avi','.mkv','.webm','.flv'],
                    ['.mp3','.wav','.ogg','.m4a','.flac']
                ).some(ext => fileName.endsWith(ext));
                break;
        }
        
        item.style.display = showItem ? 'flex' : 'none';
    });
}

// Add event listeners for category buttons
document.querySelectorAll('.category-btn').forEach(btn => {
    btn.addEventListener('click', function() {
        document.querySelectorAll('.category-btn').forEach(b => b.classList.remove('active'));
        this.classList.add('active');
        filterFilesByCategory(this.dataset.category);
    });
});

// Additional component initializations
function initFileItemHandlers() {
    const fileItems = document.querySelectorAll('.file-list-item');
    
    fileItems.forEach(item => {
        const checkbox = item.querySelector('.file-checkbox');
        
        if (checkbox) {
            checkbox.addEventListener('click', function(e) {
                e.stopPropagation();
            });
        }
        
        item.addEventListener('click', function(e) {
            if (e.target.tagName === 'INPUT' || e.target.tagName === 'A' || e.target.tagName === 'BUTTON' || 
                e.target.closest('a') || e.target.closest('button') || e.target.closest('input')) {
                return;
            }
            
            if (checkbox) {
                checkbox.checked = !checkbox.checked;
                checkbox.dispatchEvent(new Event('change'));
            }
        });
    });
}

function initSuperuserDownloadHandlers() {
    const downloadBtn = document.getElementById('downloadBtn');
    if (!downloadBtn) return;
    
    downloadBtn.addEventListener('click', function() {
        const selectedItems = [];
        document.querySelectorAll('.file-checkbox:checked').forEach(checkbox => {
            const item = checkbox.closest('.file-list-item');
            if (item) {
                selectedItems.push(item.getAttribute('data-name'));
            }
        });
        
        if (selectedItems.length === 0) {
            showToast('Please select files to download', 'error');
            return;
        }
        
        if (selectedItems.length === 1) {
            const filePath = encodeURIComponent(
                (getCurrentDir() ? getCurrentDir() + '/' : '') + selectedItems[0]
            );
            window.location.href = `/admin/download_user_file/${filePath}`;
            return;
        }
        
        fetch('/admin/download_user_zip', {
            method: "POST",
            headers: {
                "Content-Type": "application/json",
            },
            body: JSON.stringify({
                items: selectedItems,
                current_dir: getCurrentDir(),
                username: document.querySelector('.superuser-view-notice h1').textContent.replace('Viewing files of: ', '').trim()
            })
        })
        .then(response => {
            if (response.ok) return response.blob();
            throw new Error('Download failed');
        })
        .then(blob => {
            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = 'download.zip';
            document.body.appendChild(a);
            a.click();
            window.URL.revokeObjectURL(url);
            a.remove();
        })
        .catch(error => {
            showToast('Error: ' + error.message, 'error');
        });
    });
}

function initFolderTree() {
    const folderTree = document.querySelector('.folder-tree');
    if (!folderTree) return;

    folderTree.addEventListener('change', function(e) {
        if (e.target.classList.contains('folder-radio')) {
            const radio = e.target;
            if (radio.checked) {
                updateFolderSelection(radio);
            }
        }
    });

    folderTree.addEventListener('click', function(e) {
        const toggle = e.target.closest('.folder-toggle');
        if (!toggle) return;
        
        e.stopPropagation();
        const parentLi = toggle.closest('li');
        const nestedUl = parentLi.querySelector('.nested');
        
        parentLi.classList.toggle('active');
        
        const icon = toggle.querySelector('i');
        if (icon) {
            icon.classList.toggle('fa-folder');
            icon.classList.toggle('fa-folder-open');
        }
        
        if (nestedUl && nestedUl.children.length === 0) {
            loadSubfolders(parentLi);
        }
    });

    const rootFolder = document.querySelector('.folder-tree > ul > li');
    if (rootFolder) {
        loadSubfolders(rootFolder);
    }
}

function loadSubfolders(parentLi, currentPath = '', forceReload = false) {
    const path = parentLi.getAttribute('data-path') || '';
    const nestedUl = parentLi.querySelector('.nested');
    
    if (nestedUl.children.length > 0 && !forceReload) return;
    
    nestedUl.innerHTML = '<li class="loading">Loading folders...</li>';
    
    let username;
    const superuserNotice = document.querySelector('.superuser-view-notice');
    if (superuserNotice) {
        username = superuserNotice.querySelector('h1').textContent.replace('Viewing files of: ', '').trim();
    } else {
        username = document.querySelector('.dashboard-header h1').textContent.replace('Welcome, ', '').replace('!', '').trim();
    }
    
    const apiPath = path === '' ? 'root' : path;
    
    fetch(`/get_subdirectories/${encodeURIComponent(apiPath)}?username=${encodeURIComponent(username)}`)
        .then(response => {
            if (!response.ok) {
                throw new Error(`Server error: ${response.status}`);
            }
            return response.json();
        })
        .then(data => {
            if (data.error) {
                throw new Error(data.error);
            }
            
            nestedUl.innerHTML = '';
            
            if (data.subdirs && data.subdirs.length > 0) {
                data.subdirs.forEach(subdir => {
                    if (currentPath && subdir.path === currentPath) return;
                    
                    const li = document.createElement('li');
                    li.setAttribute('data-path', subdir.path);
                    const safeId = `folder-${subdir.path.replace(/[^a-zA-Z0-9]/g, '-')}`;
                    li.innerHTML = `
                        <div class="folder-item">
                            <input type="radio" name="destinationFolder" class="folder-radio" id="${safeId}">
                            <label for="${safeId}" class="folder-label">
                                <span class="folder-toggle"><i class="fas fa-folder"></i> ${subdir.name}</span>
                            </label>
                        </div>
                        <ul class="nested"></ul>
                    `;
                    nestedUl.appendChild(li);
                });
            } else {
                nestedUl.innerHTML = '<li class="empty-folder">No subfolders found</li>';
            }
        })
        .catch(error => {
            console.error('Folder loading error:', error);
            nestedUl.innerHTML = '<li class="error">Failed to load folders</li>';
        });
}

function updateFolderSelection(radio) {
    const folderName = radio.nextElementSibling.querySelector('.folder-toggle').textContent.trim();
    document.getElementById('confirmMoveBtn').textContent = `Move to ${folderName}`;
    document.getElementById('confirmMoveBtn').disabled = false;
    
    document.querySelectorAll('.folder-item').forEach(item => {
        item.classList.remove('selected-folder');
    });
    radio.closest('.folder-item').classList.add('selected-folder');
}

function initSearchHandlers() {
    const searchInput = document.querySelector('.search-input-group input');
    const clearSearch = document.querySelector('.clear-search');
    
    if (searchInput) {
        searchInput.addEventListener('keyup', function(e) {
            if (clearSearch) {
                clearSearch.style.visibility = this.value ? 'visible' : 'hidden';
            }
        });
    }
}

// Handle orientation changes
function handleOrientationChange() {
    if (window.matchMedia("(orientation: portrait)").matches) {
        // Portrait-specific adjustments
        document.documentElement.style.setProperty('--primary-font-size', '14px');
    } else {
        // Landscape-specific adjustments
        document.documentElement.style.setProperty('--primary-font-size', '16px');
    }
}

// Initial call
handleOrientationChange();

// Listen for orientation changes
window.addEventListener('orientationchange', handleOrientationChange);
window.addEventListener('resize', handleOrientationChange);

function initLoginChart() {
    const ctx = document.getElementById('loginChart').getContext('2d');
    const chartData = {
        labels: ['00:00', '04:00', '08:00', '12:00', '16:00', '20:00'],
        datasets: [{
            label: 'Logins per hour',
            data: [5, 10, 15, 20, 15, 10],
            backgroundColor: 'rgba(66, 133, 244, 0.2)',
            borderColor: 'rgba(66, 133, 244, 1)',
            borderWidth: 1
        }]
    };
    
    new Chart(ctx, {
        type: 'line',
        data: chartData,
        options: {
            responsive: true,
            maintainAspectRatio: false,
            scales: {
                y: {
                    beginAtZero: true
                }
            }
        }
    });
}
