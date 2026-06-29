/**
 * Admin Blog Editor - CodeMirror Initialization
 * Hardened version with error handling and fallback visibility
 */
(function() {
    function initEditor() {
        // Django admin standard ID for 'content' field is 'id_content'
        const element = document.getElementById('id_content') || document.querySelector('textarea[name="content"]');
        
        if (!element) {
            console.warn('Blog editor: Content textarea not found.');
            return;
        }

        // If CodeMirror isn't loaded (e.g., offline or CDN fail), don't hide the textarea
        if (typeof CodeMirror === 'undefined') {
            console.error('Blog editor: CodeMirror library not loaded. Falling back to standard textarea.');
            element.style.display = 'block';
            element.style.visibility = 'visible';
            return;
        }

        // Avoid double initialization
        if (element.nextSibling && element.nextSibling.classList && element.nextSibling.classList.contains('CodeMirror')) {
            return;
        }

        try {
            const editor = CodeMirror.fromTextArea(element, {
                mode: 'htmlmixed',
                theme: 'dracula',
                lineNumbers: true,
                lineWrapping: true,
                tabSize: 4,
                indentUnit: 4,
                matchBrackets: true,
                autoCloseBrackets: true,
                autoCloseTags: true,
                viewportMargin: Infinity
            });
            
            // Sync CodeMirror back to textarea on every change
            editor.on('change', function() {
                editor.save();
            });
            
            // Set explicit size to prevent 0-height issues
            editor.setSize("100%", 600);
            
            // Apply custom styling to the wrapper
            const wrapper = editor.getWrapperElement();
            if (wrapper) {
                wrapper.style.backgroundColor = '#282a36';
                wrapper.style.color = '#f8f8f2';
                wrapper.style.borderRadius = '1.5rem';
                wrapper.style.marginTop = '10px';
                wrapper.style.padding = '10px';
                wrapper.style.border = '2px solid #44475a';
                wrapper.style.boxShadow = '0 10px 25px -5px rgba(0, 0, 0, 0.3)';
            }
            
            // Refresh editor after a short delay to ensure correct rendering
            setTimeout(() => {
                editor.refresh();
            }, 200);

        } catch (error) {
            console.error('Blog editor: Initialization failed:', error);
            element.style.display = 'block';
            element.style.visibility = 'visible';
        }
    }

    // Run on DOMContentLoaded or immediately if already loaded
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', initEditor);
    } else {
        initEditor();
    }
})();
