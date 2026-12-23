def sum_of_squares(n):
    return sum([i * i for i in range(n + 1)])


def report(n):
    return f"Sum of squares up to {n} is {sum_of_squares(n)}"
