from rest_framework.response import Response
from rest_framework.decorators import api_view
from .serializers import RegisterSerializer


@api_view(['POST'])
def register(request):

    serializer = RegisterSerializer(data=request.data)

    if serializer.is_valid():
        serializer.save()

        return Response({
            "message": "User Registered Successfully"
        })

    return Response(serializer.errors)
