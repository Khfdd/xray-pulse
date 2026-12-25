import hmac
import json
from collections.abc import Callable
from functools import wraps
from typing import Concatenate
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.middleware.csrf import rotate_token
from django.shortcuts import redirect, render
from django.utils.crypto import constant_time_compare
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from .forms import LoginForm


def _session_proof(request: HttpRequest) -> str:
    # Bind this session to the current credentials without saving either credential.
    data = json.dumps(
        [request.session.session_key, settings.ADMIN_USERNAME, settings.ADMIN_PASSWORD]
    )
    return hmac.digest(settings.SECRET_KEY.encode(), data.encode(), "sha256").hex()


def authenticated(request: HttpRequest) -> bool:
    proof = request.session.get("panel")
    if not proof:
        return False
    if settings.ADMIN_PASSWORD and constant_time_compare(
        proof, _session_proof(request)
    ):
        return True
    request.session.flush()
    return False


def admin[**P](
    view: Callable[Concatenate[HttpRequest, P], HttpResponse],
) -> Callable[Concatenate[HttpRequest, P], HttpResponse]:
    @wraps(view)
    def protected(
        request: HttpRequest, *args: P.args, **kwargs: P.kwargs
    ) -> HttpResponse:
        if authenticated(request):
            return view(request, *args, **kwargs)
        if request.headers.get("HX-Request"):
            return HttpResponse(headers={"HX-Redirect": settings.LOGIN_URL})
        return redirect(
            settings.LOGIN_URL + "?" + urlencode({"next": request.get_full_path()})
        )

    return protected


def login(request: HttpRequest) -> HttpResponse:
    form = LoginForm(request.POST if request.method == "POST" else None)
    if form.is_valid():
        request.session.flush()
        request.session.create()
        request.session["panel"] = _session_proof(request)
        rotate_token(request)
        target = request.GET.get("next", "")
        if url_has_allowed_host_and_scheme(target, {request.get_host()}):
            return redirect(target)
        return redirect("/")
    return render(request, "login.html", {"form": form})


@require_POST
def logout(request: HttpRequest) -> HttpResponse:
    request.session.flush()
    return redirect(settings.LOGIN_URL)
