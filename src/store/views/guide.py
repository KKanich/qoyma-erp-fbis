"""In-app user guide for store staff."""
from django.contrib.auth.decorators import login_required
from django.shortcuts import render


@login_required
def help_page(request):
    """Every logged-in role (Cashier, Manager, Admin) can read the guide."""
    return render(request, 'store/help.html')
