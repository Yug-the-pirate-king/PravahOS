"""CSRF protection for cookie-authenticated courier APIs; bearer clients remain supported."""
from django.middleware.csrf import CsrfViewMiddleware, get_token
from courier.security import decode_access_token

class CourierCsrfMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        get_token(request)
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if not request.path.startswith('/api/v1/') or request.method in {'GET', 'HEAD', 'OPTIONS', 'TRACE'}:
            return None
        authorization = request.headers.get('Authorization', '')
        if authorization.startswith('Bearer ') and decode_access_token(authorization[7:]):
            return None
        # A fresh callback prevents the legacy csrf_exempt decorators bypassing this check.
        return CsrfViewMiddleware(lambda r: None).process_view(request, lambda r: None, (), {})
