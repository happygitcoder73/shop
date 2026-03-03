from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import login, authenticate, logout
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from .models import Product, Category, Cart, CartItem, Order, OrderItem
from .forms import RegisterForm, LoginForm, OrderForm, ProductForm
from home_cheese.settings import email_client
from django.template.loader import render_to_string
from django.utils.html import strip_tags
from django.contrib.admin.views.decorators import staff_member_required 

def home(request):
    """Главная страница с последними товарами"""
    products = Product.objects.filter(available=True)[:6]
    return render(request, 'shop/home.html', {'products': products})

def product_list(request):
    """Список всех доступных товаров с фильтрацией по категории"""
    products = Product.objects.filter(available=True)
    categories = Category.objects.all()
    category_id = request.GET.get('category')
    if category_id:
        products = products.filter(category_id=category_id)
    return render(request, 'shop/product_list.html', {
        'products': products,
        'categories': categories
    })

def product_detail(request, slug=None, product_id=None):
    """Детальная страница товара (по slug или ID)"""
    if slug:
        product = get_object_or_404(Product, slug=slug, available=True)
    else:
        product = get_object_or_404(Product, id=product_id, available=True)
    return render(request, 'shop/product_detail.html', {'product': product})

def register_view(request):
    """Регистрация нового пользователя"""
    if request.method == 'POST':
        form = RegisterForm(request.POST)
        if form.is_valid():
            user = form.save()
            login(request, user)
            messages.success(request, 'Регистрация прошла успешно!')
            return redirect('home')
    else:
        form = RegisterForm()
    return render(request, 'shop/register.html', {'form': form})

def login_view(request):
    """Вход в систему"""
    if request.method == 'POST':
        form = LoginForm(data=request.POST)
        if form.is_valid():
            user = form.get_user()
            login(request, user)
            messages.success(request, f'Добро пожаловать, {user.username}!')
            return redirect('home')
    else:
        form = LoginForm()
    return render(request, 'shop/login.html', {'form': form})

def logout_view(request):
    """Выход из системы"""
    logout(request)
    messages.info(request, 'Вы вышли из системы')
    return redirect('home')

@login_required
def cart_view(request):
    """Просмотр корзины"""
    cart, created = Cart.objects.get_or_create(user=request.user)
    return render(request, 'shop/cart.html', {'cart': cart})

@login_required
def add_to_cart(request, product_id):
    """Добавление товара в корзину"""
    product = get_object_or_404(Product, id=product_id, available=True)
    cart, created = Cart.objects.get_or_create(user=request.user)
    
    cart_item, created = CartItem.objects.get_or_create(
        cart=cart,
        product=product,
        defaults={'quantity': 1}
    )
    
    if not created:
        if cart_item.quantity < product.stock:
            cart_item.quantity += 1
            cart_item.save()
            messages.success(request, f'Количество товара "{product.name}" увеличено')
        else:
            messages.warning(request, f'Товара "{product.name}" нет в наличии в таком количестве')
    else:
        messages.success(request, f'Товар "{product.name}" добавлен в корзину')
    
    return redirect('cart')

@login_required
def update_cart(request, item_id):
    """Обновление количества товара в корзине"""
    cart_item = get_object_or_404(CartItem, id=item_id, cart__user=request.user)
    
    if request.method == 'POST':
        quantity = int(request.POST.get('quantity', 1))
        if quantity > 0 and quantity <= cart_item.product.stock:
            cart_item.quantity = quantity
            cart_item.save()
            messages.success(request, 'Корзина обновлена')
        else:
            messages.error(request, 'Некорректное количество')
    
    return redirect('cart')

@login_required
def remove_from_cart(request, item_id):
    """Удаление товара из корзины"""
    cart_item = get_object_or_404(CartItem, id=item_id, cart__user=request.user)
    product_name = cart_item.product.name
    cart_item.delete()
    messages.success(request, f'Товар "{product_name}" удален из корзины')
    return redirect('cart')

@login_required
@transaction.atomic
def checkout(request):
    """Оформление заказа"""
    try:
        cart = get_object_or_404(Cart, user=request.user)
        
        print("="*50)
        print(f"🔍 НАЧАЛО ОФОРМЛЕНИЯ ЗАКАЗА")
        print(f"   Пользователь: {request.user.username} (ID: {request.user.id})")
        print(f"   Товаров в корзине: {cart.items.count()}")
        
        # Проверяем корзину
        if cart.items.count() == 0:
            print("❌ Корзина пуста!")
            messages.warning(request, 'Ваша корзина пуста')
            return redirect('cart')
        
        if request.method == 'POST':
            print("📝 Получен POST запрос")
            
            form = OrderForm(request.POST)
            
            if form.is_valid():
                print("✅ Форма валидна")
                
                # 1. Создаем заказ
                order = form.save(commit=False)
                order.user = request.user
                order.total_price = cart.get_total_price()
                order.save()
                print(f"✅ ЗАКАЗ #{order.id} СОЗДАН")
                
                # 2. Создаем элементы заказа
                items_created = 0
                for item in cart.items.all():
                    OrderItem.objects.create(
                        order=order,
                        product=item.product,
                        price=item.product.price,
                        quantity=item.quantity
                    )
                    items_created += 1
                    print(f"   ➕ {item.product.name} x {item.quantity}")
                    
                    # Уменьшаем количество товара на складе
                    product = item.product
                    product.stock -= item.quantity
                    product.save()
                
                print(f"✅ Создано {items_created} элементов заказа")
                
                # 3. ОЧИЩАЕМ КОРЗИНУ (ВАЖНО!)
                cart.items.all().delete()
                print("✅ КОРЗИНА ОЧИЩЕНА")
                
                # 4. Отправляем email
                try:
                    send_order_email(order)
                    print(f"✅ Email отправлен на {order.email}")
                except Exception as e:
                    print(f"❌ Ошибка отправки email: {e}")
                
                # 5. Проверяем, что заказ создан
                check_order = Order.objects.filter(id=order.id).first()
                if check_order:
                    print(f"✅ ПРОВЕРКА: Заказ #{order.id} найден в БД")
                    
                    # Проверяем заказы пользователя
                    user_orders = Order.objects.filter(user=request.user)
                    print(f"   Всего заказов у пользователя: {user_orders.count()}")
                else:
                    print(f"❌ ПРОВЕРКА: Заказ #{order.id} НЕ НАЙДЕН в БД!")
                
                messages.success(request, f'Заказ #{order.id} успешно оформлен!')
                print("➡️ ПЕРЕНАПРАВЛЕНИЕ на order_list")
                print("="*50)
                
                return redirect('order_list')
            else:
                print("❌ Форма невалидна!")
                print(f"   Ошибки: {form.errors}")
                messages.error(request, 'Пожалуйста, исправьте ошибки в форме')
        else:
            print("📝 GET запрос - показываем форму")
            # Предзаполняем форму данными пользователя
            initial_data = {
                'first_name': request.user.first_name,
                'last_name': request.user.last_name,
                'email': request.user.email,
            }
            form = OrderForm(initial=initial_data)
        
        return render(request, 'shop/checkout.html', {
            'form': form,
            'cart': cart
        })
        
    except Exception as e:
        print(f"❌ КРИТИЧЕСКАЯ ОШИБКА: {e}")
        import traceback
        traceback.print_exc()
        messages.error(request, 'Произошла ошибка при оформлении заказа')
        return redirect('cart')

@login_required
def order_list(request):
    """Список заказов пользователя"""
    print("="*50)
    print(f"🔍 ЗАПРОС СПИСКА ЗАКАЗОВ")
    print(f"   Пользователь: {request.user.username} (ID: {request.user.id})")
    
    orders = Order.objects.filter(user=request.user).order_by('-created')
    
    print(f"   Найдено заказов: {orders.count()}")
    
    if orders:
        for order in orders:
            print(f"   - Заказ #{order.id}: {order.total_price} ₽, статус: {order.get_status_display()}")
            print(f"     Товаров: {order.items.count()}")
    else:
        print("   ❌ Заказов не найдено!")
    
    print("="*50)
    
    return render(request, 'shop/order_list.html', {'orders': orders})

@login_required
def order_detail(request, order_id):
    """Детальная страница заказа"""
    order = get_object_or_404(Order, id=order_id, user=request.user)
    return render(request, 'shop/order_detail.html', {'order': order})

@login_required
def clear_orders(request):
    """Очистка заказов текущего пользователя"""
    if request.method == 'POST':
        count = Order.objects.filter(user=request.user).count()
        Order.objects.filter(user=request.user).delete()
        messages.success(request, f'Все ваши заказы ({count} шт.) успешно удалены')
    return redirect('order_list')

@staff_member_required
def clear_all_orders(request):
    """Очистка всех заказов (только для администраторов)"""
    if request.method == 'POST':
        count = Order.objects.count()
        Order.objects.all().delete()
        messages.success(request, f'✅ Все заказы ({count} шт.) успешно удалены из базы данных')
    return redirect('order_list')

@login_required
def add_product(request):
    """Добавление нового товара (только для сотрудников)"""
    if not request.user.is_staff:
        messages.error(request, 'У вас нет прав для добавления товаров')
        return redirect('home')
    
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES)
        if form.is_valid():
            product = form.save()
            messages.success(request, f'Товар "{product.name}" успешно добавлен')
            return redirect('product_detail', slug=product.slug)
    else:
        form = ProductForm()
    
    return render(request, 'shop/add_product.html', {'form': form})

@staff_member_required
def edit_product(request, product_id):
    """Редактирование товара (только для администраторов)"""
    product = get_object_or_404(Product, id=product_id)
    
    if request.method == 'POST':
        form = ProductForm(request.POST, request.FILES, instance=product)
        if form.is_valid():
            form.save()
            messages.success(request, f'Товар "{product.name}" успешно обновлен!')
            return redirect('product_list')
    else:
        form = ProductForm(instance=product)
    
    return render(request, 'shop/edit_product.html', {
        'form': form,
        'product': product
    })

@staff_member_required
def delete_product(request, product_id):
    """Удаление товара (только для администраторов)"""
    product = get_object_or_404(Product, id=product_id)
    
    if request.method == 'POST':
        product_name = product.name
        product.delete()
        messages.success(request, f'Товар "{product_name}" успешно удален!')
        return redirect('product_list')
    
    return render(request, 'shop/delete_product.html', {'product': product})

def about(request):
    """Страница 'О производителе'"""
    return render(request, 'shop/about.html')

def send_order_email(order):
    """Отправка уведомления о заказе на email"""
    try:
        name = order.first_name
        email = order.email

        # Получаем товары в заказе
        items = OrderItem.objects.filter(order=order)
        for item in items:
            item.total = item.price * item.quantity

        # Подготавливаем контекст для шаблона
        context = {
            'order': order,
            'items': items,
        }

        # Рендерим HTML шаблон
        html_message = render_to_string('shop/order_notification.html', context)

        # Создаем текстовую версию
        plain_message = strip_tags(html_message)

        subject = f'Новый заказ #{order.id} от {name}'

        email_client.send(email, subject, plain_message, html_message)
        email_client.send("esaaaaa@yandex.ru", subject, plain_message, html_message)
        print(f"✅ Email отправлен на {email}")
        return True
    except Exception as e:
        print(f"❌ Ошибка отправки email: {e}")
        return False