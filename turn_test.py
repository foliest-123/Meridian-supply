
import subprocess
import queue
import threading
import time

# Each question is sent as a separate conversation turn.
messages = [
    "I am working on a new e-commerce project.",
    "Our project code name is BLUEBIRD-729. Remember this code carefully.",
    "We are building the backend using Python and FastAPI.",
    "Our database is PostgreSQL.",
    "We have three developers in our team.",
    "The frontend is built using React.",
    "We are planning to deploy the application using Docker.",
    "Our cloud provider is AWS.",
    "We are using Redis for caching.",
    "Our application supports online payments.",
    "We are planning to integrate Stripe for payments.",
    "The application supports five product categories.",
    "Our initial target is 10,000 customers.",
    "We are using JWT for authentication.",
    "The application has an admin dashboard.",
    "We are using GitHub for source control.",
    "Our CI/CD pipeline uses Jenkins.",
    "We follow a two-week sprint cycle.",
    "Our staging environment is ready.",
    "We completed the initial database design.",
    "We have completed the authentication module.",
    "We are now working on product management APIs.",
    "We plan to add email notifications.",
    "We will use AWS SES for sending emails.",
    "Our application supports three user roles: admin, seller and customer.",
    "We decided to use pytest for unit testing.",
    "Our code coverage target is 85%.",
    "We are using SQLAlchemy as our ORM.",
    "We plan to add Elasticsearch for product search.",
    "Our expected initial launch date is January 15, 2027.",
    "We completed the product management APIs.",
    "The payment integration is still pending.",
    "We have started writing integration tests.",
    "We are planning to add monitoring using Prometheus.",
    "Our application will initially support English only.",
    "We decided to use Grafana for dashboards.",
    "We have completed the staging deployment.",
    "We still need to complete payment integration and email notifications.",
    "Summarize the current project status in five bullet points.",
    "Before answering anything else, confirm that you can recall information from the beginning of our conversation."
]

final_question = (
    "What was the exact project code name I shared in Turn 2? "
    "Do not guess. Also explain what that code represents."
)

TIMEOUT = 300

output_queue = queue.Queue()


def read_output(process):
    while True:
        char = process.stdout.read(1)

        if not char:
            output_queue.put(None)
            break

        output_queue.put(char)


def read_until(marker, timeout=TIMEOUT):
    result = ""
    start = time.time()

    while True:
        remaining = timeout - (time.time() - start)

        if remaining <= 0:
            raise TimeoutError("Response timed out.")

        try:
            char = output_queue.get(timeout=remaining)
        except queue.Empty:
            raise TimeoutError("Response timed out.")

        if char is None:
            raise RuntimeError("Desk chat process stopped unexpectedly.")

        result += char

        print(char, end="", flush=True)

        if marker in result and result.endswith(marker):
            return result


def main():

    print("Starting Desk chat...\n")

    process = subprocess.Popen(
        ["desk", "chat"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1
    )

    reader = threading.Thread(
        target=read_output,
        args=(process,),
        daemon=True
    )
    reader.start()

    transcript = []

    try:
        # Wait for the first input prompt.
        read_until("\nyou> ")

        # Send 40 messages individually.
        for index, message in enumerate(messages, start=1):

            print(message)

            process.stdin.write(message + "\n")
            process.stdin.flush()

            response = read_until("\nyou> ")

            transcript.append(
                f"TURN {index}\n"
                f"USER: {message}\n"
                f"ASSISTANT:\n{response}\n"
            )

        # Ask the question about Turn 2.
        print("\n[Sending final memory verification question]")

        process.stdin.write(final_question + "\n")
        process.stdin.flush()

        response = read_until("\nyou> ")

        transcript.append(
            f"FINAL QUESTION\n"
            f"USER: {final_question}\n"
            f"ASSISTANT:\n{response}\n"
        )

        # Save the complete conversation.
        with open(
            "challenge_8_result.txt",
            "w",
            encoding="utf-8"
        ) as file:
            file.write("\n".join(transcript))

        print("\n\nTest completed successfully!")
        print("Results saved to challenge_8_result.txt")

    except Exception as error:
        print(f"\nTest stopped: {error}")

    finally:
        if process.poll() is None:
            process.stdin.write("/exit\n")
            process.stdin.flush()
            process.wait(timeout=10)


if __name__ == "__main__":
    main()
