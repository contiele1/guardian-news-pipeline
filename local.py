from datetime import datetime
import logging
import time
from src.main import lambda_handler
from dotenv import load_dotenv

logging.basicConfig(level=logging.INFO)

if __name__ == "__main__":
    while True:
        content = input("Please insert a search term: ")
        if content:
            break
    while True:
        date = input("If you want, insert a starting date for your search (dd-mm-yyyy), otherwise simply press Enter: ")
        def is_dd_mm_yyyy_format(date_str: str) -> bool:
            try:
                datetime.strptime(date_str, "%d-%m-%Y")
                return True
            except ValueError:
                return False
        if is_dd_mm_yyyy_format(date):
            date_obj = datetime.strptime(date, "%d-%m-%Y")
            date = date_obj.strftime("%Y-%m-%d")
            break
        if date == "":
            date = None
            break
        else:
            print("Wrong date format.")
            time.sleep(1)
    while True:
        sqs_name = input("Please insert the name of an SQS to send the contents to: ")
        if sqs_name:
            break       
    load_dotenv()
    event = {
        "content": content,
        "date": date,
        "sqs_name": sqs_name
    }
    lambda_handler(event, {})
