from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from notifications.utils.push_devices import (
    register_device,
    unregister_device
)


class FCMToken(APIView):
    """
    View to handle FCM client tokens
    """

    permission_classes = [IsAuthenticated, ]
    http_method_names = ['post', 'delete']

    def post(self, request):
        """
        Add token to the user's FCM token list
        :param request: API request
        :return: API response
        """

        try:
            # Get a random identifier from the client generated on the basis of person id and current timestamp
            # This identifier can be stored with the client and can be used to remove the token when authentication
            # is not based on session
            if not bool(request.session.session_key):
                client_identifier = request.data['client_identifier']
            else:
                client_identifier = request.session.session_key

            register_device(
                person_id=request.person.id,
                client_identifier=client_identifier,
                token=request.data['token'],
                app=request.data.get('app', '')
            )
        except (KeyError, ValidationError):
            return Response(
                data={
                    'success': False,
                    'error': 'Invalid payload'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        return Response(
            data={
                'success': True,
            },
            status=status.HTTP_201_CREATED
        )

    def delete(self, request):
        """
        Delete token from the user's FCM token list
        :param request: API request
        :return: API response
        """
        try:
            # Delete the endpoint using the client identifier when the authentication used by client
            # is not session based
            if not bool(request.session.session_key):
                client_identifier = request.data['client_identifier']
            else:
                client_identifier = request.session.session_key
            
            unregister_device(
                person_id=request.person.id,
                client_identifier=client_identifier
            )
        except KeyError:
            return Response(
                data={
                    'success': False,
                    'error': 'Invalid payload'
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        return Response(
            data={
                'success': True,
            },
            status=status.HTTP_204_NO_CONTENT
        )
