// SPDX-License-Identifier: GPL-2.0-only
// Echo Dot 2: expose the ASoC jack to the unmodified TECHO5 Dot poller.
// The machine driver owns the GPIO, debounce, amp mute and DAC routing.
#include <linux/device.h>
#include <linux/input.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/slab.h>

static struct class *switch_class;

static ssize_t state_show(struct device *dev, struct device_attribute *attr,
			  char *buf)
{
	struct input_dev *jack = dev_get_drvdata(dev);
	unsigned long flags;
	bool inserted;

	spin_lock_irqsave(&jack->event_lock, flags);
	inserted = test_bit(SW_HEADPHONE_INSERT, jack->sw) ||
		   test_bit(SW_LINEOUT_INSERT, jack->sw);
	spin_unlock_irqrestore(&jack->event_lock, flags);
	return sysfs_emit(buf, "%u\n", inserted);
}
static DEVICE_ATTR_RO(state);

static struct attribute *h2w_attrs[] = { &dev_attr_state.attr, NULL };
ATTRIBUTE_GROUPS(h2w);

static int h2w_connect(struct input_handler *handler, struct input_dev *dev,
		       const struct input_device_id *id)
{
	struct input_handle *handle;
	struct device *sw;
	int ret;

	if (!dev->phys || strcmp(dev->phys, "ALSA") || !dev->name ||
	    strcmp(dev->name, "mt-snd-card Headphone Jack"))
		return -ENODEV;

	handle = kzalloc(sizeof(*handle), GFP_KERNEL);
	if (!handle)
		return -ENOMEM;
	handle->name = "biscuit-h2w";
	handle->dev = dev;
	handle->handler = handler;
	ret = input_register_handle(handle);
	if (ret)
		goto free_handle;

	// Read the input core's current bitmap, including a plug present at boot.
	sw = device_create_with_groups(switch_class, &dev->dev, 0, dev,
				       h2w_groups, "h2w");
	if (IS_ERR(sw)) {
		ret = PTR_ERR(sw);
		input_unregister_handle(handle);
		goto free_handle;
	}
	handle->private = sw;
	return 0;

free_handle:
	kfree(handle);
	return ret;
}

static void h2w_disconnect(struct input_handle *handle)
{
	device_unregister(handle->private);
	input_unregister_handle(handle);
	kfree(handle);
}

static const struct input_device_id h2w_ids[] = {
	{
		.flags = INPUT_DEVICE_ID_MATCH_EVBIT | INPUT_DEVICE_ID_MATCH_SWBIT,
		.evbit = { BIT_MASK(EV_SW) },
		.swbit = { BIT_MASK(SW_HEADPHONE_INSERT) },
	},
	{ }
};

static struct input_handler h2w_handler = {
	.name = "biscuit-h2w",
	.id_table = h2w_ids,
	.connect = h2w_connect,
	.disconnect = h2w_disconnect,
	.passive_observer = true,
};

static int __init h2w_init(void)
{
	int ret;

	if (!of_machine_is_compatible("amazon,biscuit-puffin"))
		return -ENODEV;
	switch_class = class_create("switch");
	if (IS_ERR(switch_class))
		return PTR_ERR(switch_class);
	ret = input_register_handler(&h2w_handler);
	if (ret)
		class_destroy(switch_class);
	return ret;
}

static void __exit h2w_exit(void)
{
	input_unregister_handler(&h2w_handler);
	class_destroy(switch_class);
}

module_init(h2w_init);
module_exit(h2w_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Biscuit read-only ASoC jack switch for TECHO5 Dot");
