"""In-app user guide for store staff."""
from django.shortcuts import render

from .decorators import role_required


@role_required('Cashier', 'Manager', 'Admin')
def help_page(request):
    """Every logged-in role (Cashier, Manager, Admin) can read the guide."""
    return render(request, 'store/help.html')
