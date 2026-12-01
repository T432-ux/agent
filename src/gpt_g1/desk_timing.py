"""Local execution timing. Upstream model thinking is not observable here."""


def summarize_batches(rows):
    batches, gaps = [], []
    previous = None
    for row in rows:
        events = row.get('episode', {}).get('events', [])
        sent = [e for e in events if e['kind'] == 'command_sent']
        first = sent[0]['monotonic_s'] if sent else None
        terminal = next((e['monotonic_s'] for e in reversed(events)
                         if e['kind'] in ('completed', 'failed', 'cancelled')), None)
        if first is not None and previous is not None:
            gaps.append(max(0., first-previous))
        previous = terminal if terminal is not None else previous
        transitions = []
        returned = None
        for event in events:
            if event['kind'] == 'command_returned':
                returned = event['monotonic_s']
            elif event['kind'] == 'command_sent' and returned is not None:
                transitions.append(max(0., event['monotonic_s']-returned))
                returned = None
        batches.append({'name': row['name'], 'status': row['result']['status'],
                        'wall_duration_s': row['ended_unix']-row['started_unix'],
                        'rpc_phases_s': row.get('rpc_phases_s'),
                        'actions_dispatched': len(sent),
                        'first_command_to_terminal_s': terminal-first if first is not None and terminal is not None else None,
                        'local_action_transition_gaps_s': transitions})
    return {'batches': batches, 'execution_batches': len(rows),
            'between_batch_gaps_s': gaps,
            'local_executor_model_requests': sum(r['result'].get('routine_model_requests', 0) for r in rows),
            'upstream_model_request_count': None, 'upstream_model_thinking_s': None,
            'note': 'RPC, execution and stage spans overlap; do not sum them. Model timing needs upstream request telemetry.'}
