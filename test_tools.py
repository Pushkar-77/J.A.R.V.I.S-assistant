from tools import try_tool

# commands that must be handled
assert try_tool("what time is it").startswith("It is")
assert "Battery" in try_tool("what's my battery status")
assert "CPU" in try_tool("system status")
assert "don't know" in try_tool("can you open the pod bay doors")

# questions that must go to the model
assert try_tool("explain how a battery works") is None
assert try_tool("what is RAM") is None
assert try_tool("how does a CPU work") is None
assert try_tool("tell me about time travel") is None

print("all tool tests passed")
