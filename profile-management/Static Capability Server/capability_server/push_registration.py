"""Static source registrations or opt-in publisher-level automatic discovery."""
import copy
import json


class RegistrationError(Exception):
    def __init__(self, code, status):
        self.code, self.status = code, status


class SourceRegistrations:
    def __init__(self, config):
        if not isinstance(config, dict):
            raise ValueError('Push registrations must be an object')
        self.automatic = config.get('mode') == 'auto'
        self.config = copy.deepcopy(config)
        if self.automatic:
            publishers = config.get('publishers')
            if set(config) != {'mode', 'publishers'} or not isinstance(publishers, dict) or not publishers:
                raise ValueError('Automatic Push requires a non-empty publishers object')
            for publisher, registration in publishers.items():
                if not isinstance(publisher, str) or not publisher.strip():
                    raise ValueError('Invalid publisher ID')
                if (not isinstance(registration, dict) or set(registration) != {'publisher_epoch'}
                        or not isinstance(registration['publisher_epoch'], str)
                        or not registration['publisher_epoch'].strip()):
                    raise ValueError('Each publisher requires publisher_epoch')
        elif 'mode' in config or 'publishers' in config:
            raise ValueError('Unsupported Push registration mode')

    def check(self, state, key, event):
        """Called under the same storage transaction as event acceptance."""
        if not self.automatic:
            registration = self.config.get(key)
            if registration is None or registration['publisher_id'] != event['publisher_id']:
                raise RegistrationError('SOURCE_FORBIDDEN', 403)
            self._epoch(registration, event)
            return
        registration = self.config['publishers'].get(event['publisher_id'])
        if registration is None:
            raise RegistrationError('PUBLISHER_FORBIDDEN', 403)
        self._epoch(registration, event)
        owner = state.get('registrations', {}).get(key)
        if owner is None:
            # Adopt old accepted events without resetting their sequence or ownership.
            identity = json.loads(key)
            for record in state['events'].values():
                request = record['request']
                source = request['source']
                source_id = source.get('mcp_server_id') or source.get('agent_id')
                if [source['tool_origin'], source_id] == identity:
                    owner = request
                    break
        if owner is not None:
            if owner['publisher_id'] != event['publisher_id']:
                raise RegistrationError('SOURCE_OWNER_CONFLICT', 409)
            self._epoch(owner, event)
        state.setdefault('registrations', {})[key] = {
            'publisher_id': event['publisher_id'], 'publisher_epoch': event['publisher_epoch']}

    @staticmethod
    def _epoch(registration, event):
        if registration['publisher_epoch'] != event['publisher_epoch']:
            raise RegistrationError('EPOCH_CONFLICT', 409)
