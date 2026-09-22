import os
import json
import threading
from flask import Flask, request, jsonify, render_template, redirect, session, send_from_directory
from werkzeug.utils import secure_filename

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.abspath(os.path.join(BASE_DIR, '..', 'data'))
UPLOAD_DIR = os.path.abspath(os.path.join(BASE_DIR, '..', 'uploads'))
PRODUCTS_FILE = os.path.join(DATA_DIR, 'products.json')

os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(UPLOAD_DIR, exist_ok=True)

app = Flask(__name__, static_url_path='/static', static_folder='static', template_folder='templates')
app.url_map.strict_slashes = False
app.secret_key = os.environ.get('SECRET_KEY', 'dev-secret-please-change')
ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD', 'mwalimuhub')

DEFAULT_CATEGORIES = [
    'Schemes of Work',
    'Lesson Plans',
    'Revision Materials',
    'Assessment / Exams',
    'Teaching Aids',
    'Digital Resources',
    'Classroom Supplies'
]


def _load_categories():
    path = os.path.join(DATA_DIR, 'categories.json')
    if not os.path.exists(path):
        with open(path, 'w') as f:
            json.dump(DEFAULT_CATEGORIES, f, indent=2)
        return list(DEFAULT_CATEGORIES)
    with open(path) as f:
        return list(json.load(f))


CATEGORIES = _load_categories()

GRADES = ['PP1', 'PP2'] + [str(i) for i in range(1, 13)] + [f'Form {i}' for i in range(1, 5)]

DEFAULT_PRODUCTS = [
    {"id": 1, "name": "Premium Whiteboard Markers", "desc": "Set of 12 vibrant, non-toxic dry-erase markers for every subject.", "price": 450, "image": "", "category": "Classroom Supplies", "grade": "1"},
    {"id": 2, "name": "A4 Ruled Exercise Books", "desc": "Pack of 20 durable exercise books, perfect for class notes and homework.", "price": 650, "image": "", "category": "Classroom Supplies", "grade": "1"},
    {"id": 3, "name": "Classroom Wall Charts Set", "desc": "Colourful educational charts for maths, science, and language.", "price": 1200, "image": "", "category": "Teaching Aids", "grade": "2"},
    {"id": 4, "name": "Teacher's Planner 2026", "desc": "A weekly and termly planner to keep every lesson on track.", "price": 850, "image": "", "category": "Digital Resources", "grade": "1"},
    {"id": 5, "name": "Digital Lesson Plan Pack", "desc": "Editable templates and trackers delivered straight to your email.", "price": 300, "image": "", "category": "Lesson Plans", "grade": "3"},
    {"id": 6, "name": "Motivational Stickers Pack", "desc": "500 reward stickers to celebrate student achievement every day.", "price": 250, "image": "", "category": "Classroom Supplies", "grade": "PP1"},
    {"id": 7, "name": "Ergonomic Desk Organizer", "desc": "Keep pens, papers, and teaching tools tidy and within reach.", "price": 950, "image": "", "category": "Classroom Supplies", "grade": "1"},
    {"id": 8, "name": "Portable Projector Screen", "desc": "Lightweight 80-inch screen for presentations and school events.", "price": 4500, "image": "", "category": "Teaching Aids", "grade": "4"}
]

lock = threading.Lock()


def normalize(product):
    product.setdefault('category', '')
    product.setdefault('grade', '')
    return product


def load_products():
    with lock:
        if not os.path.exists(PRODUCTS_FILE):
            with open(PRODUCTS_FILE, 'w') as f:
                json.dump(DEFAULT_PRODUCTS, f, indent=2)
            return [normalize(p.copy()) for p in DEFAULT_PRODUCTS]
        with open(PRODUCTS_FILE, 'r') as f:
            return [normalize(p) for p in json.load(f)]


def save_products(products):
    with lock:
        with open(PRODUCTS_FILE, 'w') as f:
            json.dump(products, f, indent=2)


def next_id(products):
    return max([p['id'] for p in products], default=0) + 1


@app.route('/')
def index():
    return send_from_directory(BASE_DIR, 'index.html')


@app.route('/api/products')
def api_products():
    return jsonify(load_products())


@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        if request.form.get('password') == ADMIN_PASSWORD:
            session['admin'] = True
            return redirect('/admin')
        return render_template('login.html', error='Incorrect password')
    return render_template('login.html', error=None)


@app.route('/admin/logout')
def admin_logout():
    session.pop('admin', None)
    return redirect('/admin/login')


@app.route('/admin', methods=['GET'])
def admin_dashboard():
    if not session.get('admin'):
        return redirect('/admin/login')
    products = load_products()
    edit_id = request.args.get('edit')
    edit_product = None
    if edit_id:
        edit_product = next((p for p in products if p['id'] == int(edit_id)), None)
    return render_template('admin.html', products=products, edit_product=edit_product, categories=_load_categories(), grades=GRADES)


@app.route('/admin/products', methods=['POST'])
def save_product():
    if not session.get('admin'):
        return redirect('/admin/login')

    name = request.form.get('name', '').strip()
    desc = request.form.get('description', '').strip()
    price = int(request.form.get('price', 0))
    category = request.form.get('category', '').strip()
    grade = request.form.get('grade', '').strip()
    file = request.files.get('image')
    products = load_products()

    product_id = request.form.get('id')
    if product_id:
        product_id = int(product_id)
        product = next((p for p in products if p['id'] == product_id), None)
        if not product:
            return redirect('/admin')
        image_name = product.get('image', '')
        if file and file.filename:
            filename = secure_filename(f'{product_id}-{file.filename}')
            file.save(os.path.join(UPLOAD_DIR, filename))
            if image_name and image_name != filename:
                old_path = os.path.join(UPLOAD_DIR, image_name)
                if os.path.exists(old_path):
                    os.remove(old_path)
            image_name = filename
        product.update({'name': name, 'desc': desc, 'price': price, 'image': image_name, 'category': category, 'grade': grade})
    else:
        product_id = next_id(products)
        image_name = ''
        if file and file.filename:
            filename = secure_filename(f'{product_id}-{file.filename}')
            file.save(os.path.join(UPLOAD_DIR, filename))
            image_name = filename
        products.append({'id': product_id, 'name': name, 'desc': desc, 'price': price, 'image': image_name, 'category': category, 'grade': grade})

    save_products(products)
    return redirect('/admin')


@app.route('/admin/products/<int:product_id>/delete', methods=['POST'])
def delete_product(product_id):
    if not session.get('admin'):
        return redirect('/admin/login')
    products = load_products()
    product = next((p for p in products if p['id'] == product_id), None)
    if product:
        image = product.get('image')
        if image:
            path = os.path.join(UPLOAD_DIR, image)
            if os.path.exists(path):
                os.remove(path)
        products = [p for p in products if p['id'] != product_id]
        save_products(products)
    return redirect('/admin')


if __name__ == '__main__':
    app.run(host='0.0.0.0', port=8080, debug=False)
