"""Small ordinary command excerpts backed by existing guest-readable logs."""
import json

STREAM_JSON_BYTES=16*1024


def command_feedback(result):
    # Scientific facade feedback has its own complete structured contract.
    if not isinstance(result,dict) or result.get('original_feedback_complete') is True:
        return result
    logs=result.get('output_logs')
    if not isinstance(logs,dict):return result
    excerpt=dict(result);updated_logs=dict(logs);changed=False
    for name in ('stdout','stderr'):
        text=result.get(name);log=logs.get(name)
        if not isinstance(text,str) or not isinstance(log,dict):continue
        readable=isinstance(log.get('path'),str) and log['path'].startswith('/work/')
        # A guest may remove its current log while the capture FD remains open.
        # Keep the explicit missing-log marker; bounded excerpts promise no file.
        if not readable and log.get('path_available') is not False:continue
        # Include JSON escaping in the excerpt bound used by native transports.
        body=text
        while len(json.dumps(body,ensure_ascii=False).encode())>STREAM_JSON_BYTES:
            body=body[:len(body)//2]
        if body!=text:
            excerpt[name]=body;updated_logs[name]={**log,'excerpt_truncated':True};changed=True
    if not changed:return result
    excerpt.update(output_logs=updated_logs,output_excerpt=True)
    return excerpt
