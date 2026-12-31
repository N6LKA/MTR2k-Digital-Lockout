# MTR2k-Digital-Lockout

Software lockout for an MTR2000 repeater that runs both AllStar and Pi-Star: while digital traffic is active, the AllStar node is kept from transmitting.

**Status:** in development. Not yet installable.

## Design

A watcher on Pi-Star reports digital activity to a small listener on the AllStar node, which switches AllStar transmit off and on.
