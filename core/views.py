from rest_framework.response import Response
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def home(request):

    return Response({
        "message": "Protected Route Working",
        "user": request.user.username
    })

