def sum_of_squares(n):
    return n * (n + 1) * (2 * n + 1) // 6


def report(n):
    return f"Sum of squares up to {n} is {sum_of_squares(n)}"
