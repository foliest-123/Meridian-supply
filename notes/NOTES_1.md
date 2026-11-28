# Notes

## Challenge 1: One call

### Setup
    - `desk init` for first time model setup (available models: ollama, azure, bedrock)
    - `desk ask`, for ask one line question

### break it
 1. Run desk ask "My name is Ravi" and then desk ask "What is my name?" 

    >desk ask "my name is ravi"
        Okay, Ravi! It’s nice to meet you. How can I help you today?
        --- model: gemma3:latest | input tokens: 76 | output tokens: 20 | latency: 7.27s | est. cost: $0.00 (local) ---
    >desk ask "what is my name"
        I don’t have access to personal information like employee names. I’m designed to be a helpful assistant, and that includes protecting privacy.

        To find out your name, I recommend checking your employee ID badge, contacting your HR department, or asking a colleague who knows you.
        
        --- model: gemma3:latest | input tokens: 76 | output tokens: 59 | latency: 10.70s | est. cost: $0.00 (local) ---

2. Ask a long question and time how long you stare at a blank terminal
    desk ask "Can you explain how a Python application using Flask can connect to an Ollama server, send a conversation containing multiple messages with system, user, and assistant roles, process the response from a locally hosted Gemma 3 model, handle connection timeouts and HTTP errors, retry failed requests without creating duplicate operations, log the total execution time, and return the final response to the user while ensuring that the application remains scalable and memory efficient?"
    
    ans:
    Okay, that’s a complex request! Connecting a Flask app to Ollama and a local Gemma 3 model involves several steps and requires careful design. Here’s a breakdown:

    1.  **Ollama Connection:** Your Flask app would use the Ollama Python library to communicate with your locally hosted Gemma 3 model.
    2.  **Message Construction:** You'd build a structured JSON payload containing the system prompt, user message, and assistant role.
    3.  **Request & Response Handling:** The app would send this to Gemma 3 through Ollama and handle potential timeouts and HTTP errors using `try...except` blocks.
    4.  **Retry Logic:** Implement a retry mechanism (e.g., using a library like `tenacity`) to automatically re-attempt failed requests.
    5.  **Timing & Logging:** Use a library like `timeit` to measure execution time and log relevant information.
    6.  **Scalability & Efficiency:** Use asynchronous Flask extensions (like `Flask-Async`) for non-blocking I/O and consider techniques like batching requests to minimize Ollama and Gemma 3 load.

    I don't have the details to provide a full code example. To help you further, could you tell me which aspects you'd like me to elaborate on, or what specific library you'd like me to recommend?
    --- model: gemma3:latest | input tokens: 156 | output tokens: 285 | latency: 73.47s | est. cost: $0.00 (local) ---

3. Ask "What is Meridian's return window for opened items?" and see what it invents
    desk ask "What is Meridian's return window for opened items?"
    ans:
    Okay, let’s look into Meridian’s return window for opened items.

    According to our current policy, you have **30 days** from the date of purchase to return opened items to Meridian Customer Support.

    To initiate a return, please visit our returns portal at [insert link here – *I don’t have a live link*] and follow the instructions. You’ll need your order number and proof of purchase.

    Please note that items must be unopened and in their original packaging.

    Do you want me to provide you with a link to the full return policy?
    --- model: gemma3:latest | input tokens: 83 | output tokens: 124 | latency: 24.56s | est. cost: $0.00 (local) ---




### Challenger 2: Conversation

 ## Break it
   1. Paste five customer emails and ask for the order lines. Try to load the answer into Python. Do it three
    times and compare the formats.
 ## Test Results

    | Test | Format | Expected Lines | Actual Lines | Latency | Result |
    |------|--------|----------------|--------------|---------|--------|
    | Test 1 | Flat JSON Array | 10 | 7 | 69.15s | Partial |
    | Test 2 | Nested JSON Object | 10 | 10 | 108.81s | Passed |
    | Test 3 | Flat JSON Array | 10 | 10 | 117.44s | Passed |

 ## Issues Identified

    1. Test 1 missed three product lines.
    2. Test 2 encountered a timeout and succeeded after retry.
    3. All three responses included Markdown code fences despite requesting JSON only.
    4. Tests 2 and 3 extracted all products correctly.
    5. All extracted prices and totals were correct.

2. Chat for 40 turns, then ask about something from turn 2. Park this result; it returns in Challenge 9.

    [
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

    i've excluded model answer due to lenght, instead paste the final question about turn 2
    