from django.contrib.auth.views import LogoutView
from django.urls import path

from .views import customer


app_name = 'commerce'

urlpatterns = [
    path('', customer.catalog, name='catalog'),
    path('register/', customer.register, name='register'),
    path('login/', customer.CustomerLoginView.as_view(), name='login'),
    path('logout/', LogoutView.as_view(next_page='commerce:catalog'), name='logout'),
    path('cart/', customer.cart, name='cart'),
    path('cart/<int:pk>/', customer.change_cart, name='cart_item'),
    path('checkout/', customer.checkout, name='checkout'),
    path('orders/', customer.orders, name='orders'),
    path('orders/<int:pk>/', customer.order_detail, name='order'),
    path('orders/<int:pk>/pay/', customer.order_payment, name='payment'),
    path('fulfillment/', customer.fulfillment, name='fulfillment'),
    path('fulfillment/<int:pk>/', customer.fulfillment_detail, name='fulfillment_detail'),
    path('fulfillment/<int:pk>/advance/', customer.fulfill_order, name='fulfill'),
    path('crm/', customer.crm, name='crm'),
    path('crm/<int:pk>/', customer.crm_detail, name='crm_detail'),
]
