# The server-rendered site reuses local HTTP connections between page reads.
# Allow the Node client to retire its idle sockets first.
keepalive = 15
