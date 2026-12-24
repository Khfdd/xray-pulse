from django.contrib.auth.views import LoginView, LogoutView
from django.urls import path

from monitor import views
from monitor.forms import LoginForm

urlpatterns = [
    path(
        "login/",
        LoginView.as_view(template_name="login.html", authentication_form=LoginForm),
    ),
    path("logout/", LogoutView.as_view()),
    path("", views.listing),
    path("subscriptions/<int:pk>/", views.subscription, name="subscription"),
    path("subscriptions/<int:pk>/check/", views.check),
    path("nodes/<int:pk>/", views.node, name="node"),
    path("channels/<int:pk>/test/", views.test_channel),
]
for section in views.sections:
    for suffix, view in [
        ("", views.listing),
        ("new/", views.edit),
        ("<int:pk>/edit/", views.edit),
        ("<int:pk>/delete/", views.delete),
    ]:
        urlpatterns.append(path(f"{section}/{suffix}", view, {"section": section}))
