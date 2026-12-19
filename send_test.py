import os, json
from azure.servicebus import ServiceBusClient, ServiceBusMessage

body = {"sale_id": "TEST-001", "product_id": 1, "quantity": 2}

with ServiceBusClient.from_connection_string(os.environ["SB_CONN"]) as client:
    with client.get_queue_sender("sale-events") as sender:
        sender.send_messages(ServiceBusMessage(json.dumps(body), content_type="application/json"))
print("sent")
