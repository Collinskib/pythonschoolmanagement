let products = [];
let searchQuery = '';
let categoryFilter = '';
let gradeFilter = '';
let sortFilter = 'default';

const gradients = [
  'linear-gradient(135deg, #14b8a6, #0f766e)',
  'linear-gradient(135deg, #6366f1, #4338ca)',
  'linear-gradient(135deg, #f59e0b, #d97706)',
  'linear-gradient(135deg, #ec4899, #be185d)',
  'linear-gradient(135deg, #06b6d4, #0891b2)',
  'linear-gradient(135deg, #84cc16, #65a30d)',
  'linear-gradient(135deg, #8b5cf6, #7c3aed)',
  'linear-gradient(135deg, #0ea5e9, #0284c7)'
];

const cart = {};

const productGrid = document.getElementById('productGrid');
const cartToggle = document.getElementById('cartToggle');
const cartPanel = document.getElementById('cartPanel');
const cartOverlay = document.getElementById('cartOverlay');
const closeCart = document.getElementById('closeCart');
const cartItems = document.getElementById('cartItems');
const cartCount = document.getElementById('cartCount');
const cartTotal = document.getElementById('cartTotal');
const orderNow = document.getElementById('orderNow');
const toast = document.getElementById('toast');
const searchForm = document.getElementById('searchForm');
const searchInput = document.getElementById('searchInput');
const categorySelect = document.getElementById('categoryFilter');
const gradeSelect = document.getElementById('gradeFilter');
const sortSelect = document.getElementById('sortFilter');

function formatCurrency(amount) {
  return `KSh ${amount.toLocaleString()}`;
}

function thumbStyle(product) {
  if (product.image) {
    return `background-image: url('/uploads/${product.image}'); color: transparent;`;
  }
  return `background-image: ${gradients[product.id % gradients.length]};`;
}

function populateFilters() {
  const categories = [...new Set(products.map(p => p.category).filter(Boolean))].sort();
  const grades = [...new Set(products.map(p => p.grade).filter(Boolean))].sort();

  categorySelect.innerHTML = '<option value="">All categories</option>' +
    categories.map(c => `<option value="${c}">${c}</option>`).join('');
  gradeSelect.innerHTML = '<option value="">All grades</option>' +
    grades.map(g => `<option value="${g}">${g}</option>`).join('');

  categorySelect.value = categoryFilter;
  gradeSelect.value = gradeFilter;
}

async function loadProducts() {
  try {
    const res = await fetch('/api/products');
    products = await res.json();
  } catch (e) {
    products = [];
  }
  populateFilters();
  renderProducts();
  updateCartUI();
}

function getFilteredProducts() {
  const q = searchQuery.trim().toLowerCase();
  let list = products.filter(product => {
    const matchesSearch = !q ||
      product.name.toLowerCase().includes(q) ||
      product.desc.toLowerCase().includes(q) ||
      product.category.toLowerCase().includes(q) ||
      product.grade.toLowerCase().includes(q);
    const matchesCategory = !categoryFilter || product.category === categoryFilter;
    const matchesGrade = !gradeFilter || product.grade === gradeFilter;
    return matchesSearch && matchesCategory && matchesGrade;
  });

  if (sortFilter === 'price-asc') {
    list = list.sort((a, b) => a.price - b.price);
  } else if (sortFilter === 'price-desc') {
    list = list.sort((a, b) => b.price - a.price);
  } else if (sortFilter === 'name') {
    list = list.sort((a, b) => a.name.localeCompare(b.name));
  }

  return list;
}

function renderProducts() {
  const filtered = getFilteredProducts();
  if (filtered.length === 0) {
    productGrid.innerHTML = `<p class="empty" style="grid-column: 1 / -1; text-align: center; padding: 3rem 1rem;">No products found.</p>`;
    return;
  }
  productGrid.innerHTML = filtered.map((product, index) => `
    <article class="product-card" style="animation-delay: ${index * 0.08}s">
      <div class="product-thumb" style="${thumbStyle(product)}">${product.name.charAt(0)}</div>
      <h3>${product.name}</h3>
      <p class="desc">${product.desc}</p>
      <div class="product-meta">
        <span class="badge">${product.category}</span>
        <span class="badge">${product.grade}</span>
      </div>
      <p class="price">${formatCurrency(product.price)}</p>
      <div class="product-actions">
        <button class="btn btn-primary add-to-cart" data-id="${product.id}">Add to Cart</button>
        <button class="btn btn-secondary quick-order" data-id="${product.id}">Quick Order</button>
      </div>
    </article>
  `).join('');

  productGrid.querySelectorAll('.add-to-cart').forEach(button => {
    button.addEventListener('click', () => {
      const id = parseInt(button.dataset.id);
      addToCart(id);
    });
  });

  productGrid.querySelectorAll('.quick-order').forEach(button => {
    button.addEventListener('click', () => {
      const id = parseInt(button.dataset.id);
      quickOrder(id);
    });
  });
}

function applyFilters() {
  categoryFilter = categorySelect.value;
  gradeFilter = gradeSelect.value;
  sortFilter = sortSelect.value;
  renderProducts();
}

function setSearch(query) {
  searchQuery = query;
  renderProducts();
}

function addToCart(id) {
  cart[id] = (cart[id] || 0) + 1;
  updateCartUI();
  showToast('Added to cart');
  pulseCart();
}

function removeFromCart(id) {
  delete cart[id];
  updateCartUI();
}

function updateQuantity(id, change) {
  cart[id] = (cart[id] || 0) + change;
  if (cart[id] <= 0) {
    delete cart[id];
  }
  updateCartUI();
}

function getCartTotal() {
  return Object.entries(cart).reduce((sum, [id, qty]) => {
    const product = products.find(p => p.id === parseInt(id));
    return sum + (product ? product.price * qty : 0);
  }, 0);
}

function getItemCount() {
  return Object.values(cart).reduce((sum, qty) => sum + qty, 0);
}

function updateCartUI() {
  const count = getItemCount();
  cartCount.textContent = count;
  cartCount.classList.toggle('show', count > 0);
  cartTotal.textContent = formatCurrency(getCartTotal());

  const entries = Object.entries(cart);
  if (entries.length === 0) {
    cartItems.innerHTML = '<p class="empty">Your cart is empty. Add some teacher essentials.</p>';
  } else {
    cartItems.innerHTML = entries.map(([id, qty]) => {
      const product = products.find(p => p.id === parseInt(id));
      return `
        <div class="cart-item" data-id="${id}">
          <div class="cart-item-thumb" style="${thumbStyle(product)}">${product.name.charAt(0)}</div>
          <div class="cart-item-info">
            <h4>${product.name}</h4>
            <p class="item-price">${formatCurrency(product.price)} x ${qty}</p>
          </div>
          <div class="qty-controls">
            <button class="qty-btn minus" data-id="${id}">-</button>
            <span class="qty">${qty}</span>
            <button class="qty-btn plus" data-id="${id}">+</button>
          </div>
          <button class="remove-item" data-id="${id}">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <polyline points="3 6 5 6 21 6"></polyline>
              <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"></path>
            </svg>
          </button>
        </div>
      `;
    }).join('');

    cartItems.querySelectorAll('.minus').forEach(button => {
      button.addEventListener('click', () => updateQuantity(parseInt(button.dataset.id), -1));
    });
    cartItems.querySelectorAll('.plus').forEach(button => {
      button.addEventListener('click', () => updateQuantity(parseInt(button.dataset.id), 1));
    });
    cartItems.querySelectorAll('.remove-item').forEach(button => {
      button.addEventListener('click', () => removeFromCart(parseInt(button.dataset.id)));
    });
  }

  orderNow.disabled = entries.length === 0;
}

function openCart() {
  cartPanel.classList.add('open');
  cartOverlay.classList.add('open');
  document.body.style.overflow = 'hidden';
}

function closeCartPanel() {
  cartPanel.classList.remove('open');
  cartOverlay.classList.remove('open');
  document.body.style.overflow = '';
}

function showToast(message) {
  toast.textContent = message;
  toast.classList.add('show');
  setTimeout(() => toast.classList.remove('show'), 2200);
}

function pulseCart() {
  cartToggle.style.transform = 'scale(1.2)';
  setTimeout(() => cartToggle.style.transform = '', 200);
}

function buildWhatsAppText(lines, total) {
  const itemsText = lines.map(line => `- ${line}`).join('%0A');
  return `Hello Mwalimu Hub,%0A%0AI would like to place an order:%0A${itemsText}%0A%0ATotal: ${total}%0A%0APlease confirm availability and payment details. Thank you!`;
}

function openWhatsApp(text) {
  window.open(`https://wa.me/254746677888?text=${text}`, '_blank');
}

function quickOrder(id) {
  const product = products.find(p => p.id === id);
  const text = buildWhatsAppText([`${product.name} x 1 (${formatCurrency(product.price)})`], formatCurrency(product.price));
  openWhatsApp(text);
}

function orderCart() {
  const entries = Object.entries(cart);
  if (entries.length === 0) return;

  const lines = entries.map(([id, qty]) => {
    const product = products.find(p => p.id === parseInt(id));
    return `${product.name} x ${qty} (${formatCurrency(product.price * qty)})`;
  });
  const total = formatCurrency(getCartTotal());
  const text = buildWhatsAppText(lines, total);
  openWhatsApp(text);
}

cartToggle.addEventListener('click', openCart);
closeCart.addEventListener('click', closeCartPanel);
cartOverlay.addEventListener('click', closeCartPanel);
orderNow.addEventListener('click', orderCart);

searchInput.addEventListener('input', () => setSearch(searchInput.value));
searchForm.addEventListener('submit', (e) => {
  e.preventDefault();
  setSearch(searchInput.value);
});

categorySelect.addEventListener('change', applyFilters);
gradeSelect.addEventListener('change', applyFilters);
sortSelect.addEventListener('change', applyFilters);

loadProducts();
