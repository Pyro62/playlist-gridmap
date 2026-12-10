import boto3
from config import AWS_REGION, SQS_QUEUE_URL
import json

def message_unpacker(message:str):
    try:
        data = json.loads(message)
        if not isinstance(data, dict):
            raise ValueError(f"Expected a JSON object, got {type(data).__name__}")
        return data
    except json.JSONDecodeError as err:
        raise ValueError(f"Invalid JSON: {err}") from err

_sqs = None

def client():
    global _sqs
    if _sqs is None:
        _sqs = boto3.client("sqs", region_name=AWS_REGION)
    return _sqs
def receive_messages(max_messages: int = 10) -> list[dict]:
    resp = client().receive_message(QueueUrl=SQS_QUEUE_URL, MaxNumberOfMessages=max_messages, WaitTimeSeconds=20)
    return resp.get("Messages", [])   # raw messages; caller uses message_unpacker(msg["Body"])

def delete_messages(messages: list[dict]):
    if messages:
        client().delete_message_batch(QueueUrl=SQS_QUEUE_URL, Entries=[
            {"Id": str(i), "ReceiptHandle": m["ReceiptHandle"]} for i, m in enumerate(messages)])

def send_uris(uris: list[str]) -> list[str]:
    failed = []
    for i in range(0, len(uris), 10):
        chunk = uris[i:i + 10]
        resp = client().send_message_batch(QueueUrl=SQS_QUEUE_URL, Entries=[
            {"Id": str(j), "MessageBody": json.dumps({"uri": u})} for j, u in enumerate(chunk)])
        failed += [chunk[int(f["Id"])] for f in resp.get("Failed", [])]
    return failed
