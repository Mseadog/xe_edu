import asyncio


async def task_b():
    print("B start")
    await asyncio.sleep(3)
    print("B end")
    return 100


async def task_c():
    print("C start")
    await asyncio.sleep(4)
    print("C end")


async def main():
    task_c_obj = asyncio.create_task(task_c())
    task_b_obj = asyncio.create_task(task_b())

    print("A waiting B")

    result = await task_b_obj

    print("A got:", result)


asyncio.run(main())
