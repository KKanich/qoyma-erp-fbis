from django.contrib.auth.forms import AuthenticationForm
from django.contrib.auth.views import LoginView


class StaffLoginForm(AuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if user.role not in ('Cashier', 'Manager', 'Admin'):
            raise self.get_invalid_login_error()


class StoreLoginView(LoginView):
    template_name = 'store/login.html'
    authentication_form = StaffLoginForm
