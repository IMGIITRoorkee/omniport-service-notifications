from notifications.redisdb import PushEndpoint


def register_endpoint(person_id, field, token):
    """
    Register a token under a field of the person.
    Safe to call on every launch of a client.
    :param person_id: Person's db id
    :param field: Client identifier the token is registered under
    :param token: FCM token
    :return: success True/False
    """

    # A phone that changed hands after an offline logout still has the
    # previous person's token, which must stop getting their pushes
    owner = PushEndpoint.owner(token)
    if owner is not None and owner != (person_id, field):
        PushEndpoint.remove(*owner, token)

    # A refreshed token replaces the old one, whose owner is forgotten too
    previous_token = PushEndpoint.fetch_one(person_id, field)
    if previous_token is not None and previous_token != token:
        PushEndpoint.remove(person_id, field, previous_token)

    return PushEndpoint(
        person_id=person_id,
        session_id=field,
        endpoint=token
    ).save()


def unregister_endpoint(person_id, field):
    """
    Forget the token under a field of the person
    :param person_id: Person's db id
    :param field: Client identifier the token is registered under
    :return: success True/False
    """

    return PushEndpoint.delete(person_id, field)
