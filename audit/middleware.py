import uuid


class CorrelationIdMiddleware:
    """Asigna o valida X-Correlation-ID en cada solicitud para trazabilidad y auditoría."""

    header_name = 'HTTP_X_CORRELATION_ID'
    response_header = 'X-Correlation-ID'

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        raw_header = request.META.get(self.header_name, '').strip()
        try:
            correlation_id = uuid.UUID(raw_header) if raw_header else uuid.uuid4()
        except ValueError:
            correlation_id = uuid.uuid4()

        request.correlation_id = correlation_id
        response = self.get_response(request)
        response[self.response_header] = str(correlation_id)
        return response
