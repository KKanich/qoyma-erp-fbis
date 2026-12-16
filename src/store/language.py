"""Language is chosen only with the EN / RU / KZ switch (session/cookie), never guessed from the browser.

English is the default; the browser's Accept-Language header is ignored so every computer
starts the same way (important for demos and browser tests).
"""


class IgnoreBrowserLanguageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request.META.pop('HTTP_ACCEPT_LANGUAGE', None)
        return self.get_response(request)
