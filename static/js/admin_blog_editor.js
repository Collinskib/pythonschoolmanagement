document.addEventListener('DOMContentLoaded', function() {
    const selector = 'textarea[name="content"]';
    const element = document.querySelector(selector);
    
    if (element) {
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
        
        // Ensure the original textarea is updated before form submission
        editor.on('change', function() {
            editor.save();
        });
        
        // Set a comfortable height
        editor.setSize(null, 600);
        
        // Optional: Force a refresh if it's hidden or inside a tab
        setTimeout(() => editor.refresh(), 100);
    }
});
