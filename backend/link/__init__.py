"""v1.5 Cloud + laptop: the cloud server runs chat, memory and approvals; the laptop runs the tools that need its disk.

The laptop dials OUT to the cloud (wss://<cloud>/ws/laptop) and answers four requests: run a read tool, prepare
(and classify) a change, run an approved change, and resolve a path. Nothing on the laptop listens for the cloud.
"""
