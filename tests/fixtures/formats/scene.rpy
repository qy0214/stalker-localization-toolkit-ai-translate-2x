# A small playable scene with dialogue, menus and a translation block.
label start:
    narrator "Welcome to the Zone, [player]."
    e "Keep {item} safe."

    menu:
        "Enter the zone.":
            jump camp
        "Stay at the camp.":
            return

    narrator """You can find artifacts
near the anomaly."""

label camp:
    trader "Fresh artifacts for sale!"

translate zh camp:
    old "Fresh artifacts for sale!"
    new "这里有新鲜的遗物！"
